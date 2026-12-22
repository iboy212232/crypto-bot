"""Copy Trading — paper-only copy-trading engine (Stage 11).

Read-only, advisory copy trading: watches KOL / smart-money wallets (Stage 9/10
intel), detects on-chain activity that looks like a trade, and records paper
copy signals.  NEVER executes real transactions, signs, or moves funds.
LIVE_MODE stays off; copy signals are paper/advisory only.

Persistence (additive): copy_watchlist + copy_signals tables in the ML SQLite.
All logic testable offline with fixtures.
"""

# Spis treści (główne elementy):
# - CopySignal
# - _ensure_copy_tables
# - CopyWatchlist
# - detect_copy_signals
# - _ui_amount
# - record_copy_signal
# - get_copy_signal
# - list_copy_signals
# - mark_copied
# - copy_summary
# - _to_float
# - CopyTrader



import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB
from .wallet import (
    WalletIntel, SOURCE_GMGM, SOURCE_RPC,
    DATA_QUALITY_OK, DATA_QUALITY_DEGRADED, DATA_QUALITY_UNAVAILABLE,
    FINALITY_CONFIRMED, FINALITY_UNKNOWN,
    _ensure_wallet_table, _insert_wallet_snapshot,
)

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

COPY_VERSION = 1
EVENT_VERSION = 1

COPY_WATCHLIST_TABLE = "copy_watchlist"
COPY_SIGNALS_TABLE = "copy_signals"
COPY_EVENTS_TABLE = "copy_events"
COPY_MODULE_STATE_TABLE = "copy_module_state"
COPY_AUDIT_TABLE = "copy_audit_events"
COPY_DECISIONS_TABLE = "copy_decisions"

# Watchlist labels
LABEL_KOL = "kol"
LABEL_SMART_MONEY = "smart_money"
LABEL_WHALE = "whale"

# Copy actions (legacy action values kept for backwards compatibility)
ACTION_BUY = "buy"
ACTION_SELL = "sell"
ACTION_TRANSFER = "transfer"

# Canonical event types
EVENT_BUY = "BUY"
EVENT_SELL = "SELL"
EVENT_REDUCE = "REDUCE"
EVENT_CLOSE = "CLOSE"
EVENT_TRANSFER = "TRANSFER"
EVENT_UNKNOWN = "UNKNOWN"
COPYABLE_EVENTS = frozenset((EVENT_BUY, EVENT_SELL, EVENT_REDUCE, EVENT_CLOSE))

# Reason codes (fail-closed vocabulary)
REASON_BASELINE = "BASELINE"
REASON_BALANCE_DELTA = "BALANCE_DELTA_OK"
REASON_DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
REASON_DATA_DEGRADED = "DATA_DEGRADED"
REASON_FINALITY_UNKNOWN = "FINALITY_UNKNOWN"
REASON_STALE_EVENT = "STALE_EVENT"
REASON_STALE_BASELINE = "STALE_BASELINE"
REASON_SOURCE_GAP = "SOURCE_GAP"
REASON_NO_BALANCE_DATA = "NO_BALANCE_DATA"
REASON_TRANSFER = "TRANSFER_NOT_COPIED"
REASON_UNKNOWN_EVENT = "UNKNOWN_EVENT"
REASON_DUPLICATE = "DUPLICATE_EVENT"
REASON_CHECKPOINT_HELD = "CHECKPOINT_HELD"
REASON_UNSUPPORTED_EVENT = "UNSUPPORTED_EVENT"
REASON_NO_QUOTE = "NO_QUOTE"
REASON_QUOTE_STALE = "QUOTE_STALE"
REASON_QUOTE_MISMATCH = "QUOTE_MISMATCH"
REASON_PRICE_IMPACT = "PRICE_IMPACT_TOO_HIGH"
REASON_NO_RISK_AUTHORIZER = "NO_RISK_AUTHORIZER"
REASON_RISK_REJECTED = "RISK_REJECTED"
REASON_NO_POSITION = "NO_COPY_POSITION"
REASON_NO_SIZING_DATA = "NO_SIZING_DATA"
REASON_WALLET_PAUSED = "WALLET_PAUSED"
REASON_LIVE_DISABLED = "LIVE_DISABLED"

# Copy decisions: the decision engine NEVER authorises risk.
DECISION_COPY_BUY = "COPY_BUY"
DECISION_COPY_SELL = "COPY_SELL"
DECISION_COPY_PARTIAL_SELL = "COPY_PARTIAL_SELL"
DECISION_IGNORE = "IGNORE"
DECISION_WAIT_FOR_DATA = "WAIT_FOR_DATA"
DECISION_REJECT_RISK = "REJECT_RISK"
DECISION_REJECT_STALE = "REJECT_STALE"
DECISION_REJECT_UNSUPPORTED_EVENT = "REJECT_UNSUPPORTED_EVENT"

# Sizing policies. Amounts are SOL-denominated unless stated otherwise.
SIZING_FIXED_AMOUNT = "FIXED_AMOUNT"
SIZING_SOURCE_RATIO = "SOURCE_RATIO"
SIZING_PORTFOLIO_PERCENT = "PORTFOLIO_PERCENT"
SIZING_RISK_BASED = "RISK_BASED"
SIZING_POLICIES = frozenset((SIZING_FIXED_AMOUNT, SIZING_SOURCE_RATIO,
                             SIZING_PORTFOLIO_PERCENT, SIZING_RISK_BASED))

MODE_PAPER = "PAPER"
MODE_LIVE = "LIVE"
SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000
DECISION_VERSION = 1

# Defaults
DEFAULT_COPY_ENABLED = False          # auto-copy off by default (paper advisory)
DEFAULT_COPY_MAX_POSITION_USD = 100.0
DEFAULT_COPY_SLIPPAGE_BPS = 50.0
DEFAULT_COPY_CONFIDENCE_MIN = "low"
DEFAULT_MAX_EVENT_AGE_SEC = 60.0
DEFAULT_MAX_SNAPSHOT_GAP_SEC = 900.0
DEFAULT_COPY_FIXED_SOL = 0.05
DEFAULT_COPY_SOURCE_RATIO = 0.1
DEFAULT_COPY_PORTFOLIO_PERCENT = 0.05
DEFAULT_COPY_MAX_QUOTE_AGE_SEC = 10.0
DEFAULT_COPY_MAX_PRICE_IMPACT_PCT = 10.0


# ---------------------------------------------------------------------------
# Copy signal container
# ---------------------------------------------------------------------------


class CopySignal(dict):
    """A paper copy signal detected from a watched wallet."""

    def __init__(self, address: str, token: str, action: str,
                 amount_usd: Optional[float] = None, source_tx: Optional[str] = None,
                 confidence: str = "low", label: Optional[str] = None, **fields):
        super().__init__()
        self["signal_id"] = fields.pop("signal_id", str(uuid.uuid4()))
        self["address"] = str(address)
        self["token"] = str(token) if token is not None else None
        self["action"] = action
        self["amount_usd"] = amount_usd
        self["source_tx"] = source_tx
        self["confidence"] = confidence
        self["label"] = label
        self["ts"] = fields.pop("ts", time.time())
        self["copied"] = bool(fields.pop("copied", False))
        self["copy_result"] = fields.pop("copy_result", None)
        for k, v in fields.items():
            self[k] = v
        self.__dict__.update(self)

    def to_dict(self) -> dict:
        return dict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), allow_nan=False, default=str)

    def __getattr__(self, name):
        if name in self:
            return self[name]
        raise AttributeError(name)

    def __repr__(self):
        return (f"CopySignal(id={self.get('signal_id')[:8]}!r, "
                f"addr={self.get('address')!r}, action={self.get('action')!r})")


# ---------------------------------------------------------------------------
# Watchlist persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_copy_tables(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {COPY_WATCHLIST_TABLE} (
        id TEXT PRIMARY KEY,
        address TEXT NOT NULL UNIQUE,
        label TEXT NOT NULL DEFAULT '{LABEL_SMART_MONEY}',
        enabled INTEGER NOT NULL DEFAULT 1,
        added_at REAL NOT NULL DEFAULT (unixepoch()),
        note TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_copy_watchlist_address
        ON {COPY_WATCHLIST_TABLE}(address);
    CREATE INDEX IF NOT EXISTS idx_copy_watchlist_enabled
        ON {COPY_WATCHLIST_TABLE}(enabled);

    CREATE TABLE IF NOT EXISTS {COPY_SIGNALS_TABLE} (
        signal_id TEXT PRIMARY KEY,
        address TEXT NOT NULL,
        token TEXT,
        action TEXT NOT NULL,
        amount_usd REAL,
        token_amount REAL,
        source_tx TEXT,
        slot TEXT,
        observed_price REAL,
        confidence TEXT NOT NULL DEFAULT 'low',
        label TEXT,
        ts REAL NOT NULL DEFAULT (unixepoch()),
        copied INTEGER NOT NULL DEFAULT 0,
        copy_result TEXT,
        decision TEXT,
        reason TEXT,
        paper_trade_id TEXT,
        baseline_status TEXT,
        dedup_key TEXT,
        raw_json TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_copy_signals_address
        ON {COPY_SIGNALS_TABLE}(address);
    CREATE INDEX IF NOT EXISTS idx_copy_signals_ts
        ON {COPY_SIGNALS_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_copy_signals_copied
        ON {COPY_SIGNALS_TABLE}(copied);

    CREATE TABLE IF NOT EXISTS {COPY_EVENTS_TABLE} (
        event_id TEXT PRIMARY KEY,
        address TEXT NOT NULL,
        source_wallet TEXT,
        signature TEXT,
        slot TEXT,
        event_index INTEGER,
        block_time REAL,
        observed_at REAL NOT NULL,
        finality_status TEXT,
        event_type TEXT NOT NULL,
        input_mint TEXT,
        output_mint TEXT,
        input_amount_raw TEXT,
        output_amount_raw TEXT,
        token_amount REAL,
        data_quality TEXT,
        normalizer_version INTEGER NOT NULL DEFAULT {EVENT_VERSION},
        reason_codes TEXT,
        processing_status TEXT NOT NULL DEFAULT 'RECORDED',
        source TEXT,
        provenance TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_copy_events_address
        ON {COPY_EVENTS_TABLE}(address, observed_at);
    CREATE INDEX IF NOT EXISTS idx_copy_events_signature
        ON {COPY_EVENTS_TABLE}(signature);

    CREATE TABLE IF NOT EXISTS {COPY_MODULE_STATE_TABLE} (
        state_key TEXT PRIMARY KEY,
        address TEXT,
        checkpoint_ts REAL,
        checkpoint_slot TEXT,
        checkpoint_signature TEXT,
        status TEXT,
        detail TEXT,
        updated_at REAL NOT NULL DEFAULT (unixepoch())
    );

    CREATE TABLE IF NOT EXISTS {COPY_AUDIT_TABLE} (
        audit_id TEXT PRIMARY KEY,
        ts REAL NOT NULL,
        event_id TEXT,
        signal_id TEXT,
        address TEXT,
        action TEXT NOT NULL,
        scope TEXT,
        actor TEXT,
        reason_codes TEXT,
        detail TEXT,
        schema_version INTEGER NOT NULL DEFAULT {EVENT_VERSION}
    );
    CREATE INDEX IF NOT EXISTS idx_copy_audit_ts ON {COPY_AUDIT_TABLE}(ts);

    CREATE TABLE IF NOT EXISTS {COPY_DECISIONS_TABLE} (
        decision_id TEXT PRIMARY KEY,
        signal_id TEXT,
        event_id TEXT UNIQUE,
        address TEXT,
        token TEXT,
        decision TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT '{MODE_PAPER}',
        sizing_policy TEXT,
        amount_raw TEXT,
        quote_id TEXT,
        quote_age_ms REAL,
        price_impact_pct REAL,
        risk_approved INTEGER NOT NULL DEFAULT 0,
        risk_result TEXT,
        reason_codes TEXT,
        rules_version INTEGER NOT NULL DEFAULT {DECISION_VERSION},
        input_snapshot TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_copy_decisions_address
        ON {COPY_DECISIONS_TABLE}(address, created_at);
    CREATE INDEX IF NOT EXISTS idx_copy_decisions_signal
        ON {COPY_DECISIONS_TABLE}(signal_id);
    """)
    # Additive migration for databases created before new Phase C columns existed.
    try:
        cols = {r[1] for r in con.execute(
            f"PRAGMA table_info({COPY_SIGNALS_TABLE})").fetchall()}
        additions = {
            "token_amount": "REAL",
            "slot": "TEXT",
            "observed_price": "REAL",
            "decision": "TEXT",
            "reason": "TEXT",
            "paper_trade_id": "TEXT",
            "baseline_status": "TEXT",
            "dedup_key": "TEXT",
            "event_id": "TEXT",
            "event_type": "TEXT",
            "data_quality": "TEXT",
            "finality_status": "TEXT",
            "reason_codes": "TEXT",
            "normalizer_version": "INTEGER",
            "source_wallet": "TEXT",
            "signature": "TEXT",
            "observed_at": "REAL",
            "event_index": "INTEGER",
            "snapshot_digest": "TEXT",
        }
        for col, typ in additions.items():
            if col not in cols:
                con.execute(f"ALTER TABLE {COPY_SIGNALS_TABLE} ADD COLUMN {col} {typ}")
                con.commit()
        # index for legacy dedup (not UNIQUE: legacy rows may contain duplicates)
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_copy_signals_dedup ON {COPY_SIGNALS_TABLE}(dedup_key)")
        # event_id is the idempotency key; legacy rows have NULL and stay valid.
        con.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_copy_signals_event_id "
                    f"ON {COPY_SIGNALS_TABLE}(event_id) WHERE event_id IS NOT NULL")
        con.commit()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Watchlist management
# ---------------------------------------------------------------------------


class CopyWatchlist:
    """Managed list of wallets to watch for copy signals."""

    def __init__(self, db_path=DEFAULT_DB):
        self.db_path = db_path

    def _con(self):
        return connect(self.db_path)

    def add(self, address: str, label: str = LABEL_SMART_MONEY,
            enabled: bool = True, note: Optional[str] = None) -> str:
        """Add an address to the watchlist.  Idempotent (address UNIQUE)."""
        now = time.time()
        wid = str(uuid.uuid4())
        con = self._con()
        try:
            _ensure_copy_tables(con)
            con.execute(
                f"INSERT INTO {COPY_WATCHLIST_TABLE} "
                f"(id, address, label, enabled, added_at, note) "
                f"VALUES (?, ?, ?, ?, ?, ?) "
                f"ON CONFLICT(address) DO UPDATE SET "
                f"label=excluded.label, enabled=excluded.enabled, note=excluded.note",
                (wid, str(address), label, 1 if enabled else 0, now, note),
            )
            con.commit()
        finally:
            con.close()
        return wid

    def import_accounts(self, accounts):
        """One transaction, preserving existing labels, notes and pause settings."""
        con = self._con()
        try:
            _ensure_copy_tables(con)
            now = time.time()
            rows = [(str(uuid.uuid4()), a, kind, int(kind == "wallet"), now)
                    for a, kind in accounts.items()]
            cur = con.executemany(
                f"INSERT INTO {COPY_WATCHLIST_TABLE} (id,address,label,enabled,added_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(address) DO NOTHING", rows)
            count = cur.rowcount
            con.commit()
            return count
        finally:
            con.close()

    def remove(self, address: str) -> bool:
        con = self._con()
        try:
            _ensure_copy_tables(con)
            cur = con.execute(
                f"DELETE FROM {COPY_WATCHLIST_TABLE} WHERE address=?", (str(address),))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()

    def set_enabled(self, address: str, enabled: bool) -> bool:
        con = self._con()
        try:
            _ensure_copy_tables(con)
            cur = con.execute(
                f"UPDATE {COPY_WATCHLIST_TABLE} SET enabled=? WHERE address=?",
                (1 if enabled else 0, str(address)),
            )
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()

    def get_entries(self, enabled_only: bool = False) -> list[dict]:
        con = self._con()
        try:
            _ensure_copy_tables(con)
            if enabled_only:
                rows = con.execute(
                    f"SELECT * FROM {COPY_WATCHLIST_TABLE} WHERE enabled=1 "
                    f"ORDER BY added_at DESC").fetchall()
            else:
                rows = con.execute(
                    f"SELECT * FROM {COPY_WATCHLIST_TABLE} ORDER BY added_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def addresses(self, enabled_only: bool = True) -> list[str]:
        return [r["address"] for r in self.get_entries(enabled_only=enabled_only)
                if not enabled_only or r["label"] != "wallet"]

    def discovery_addresses(self):
        return [r["address"] for r in self.get_entries(enabled_only=True)]


# ---------------------------------------------------------------------------
# Signal detection from wallet snapshots
# ---------------------------------------------------------------------------


def _begin_write(con):
    """Start a write transaction on SQLite or Postgres, tolerating an open one."""
    backend = str(getattr(con, "backend", "sqlite") or "sqlite").lower()
    stmt = "BEGIN" if "postgres" in backend else "BEGIN IMMEDIATE"
    try:
        con.execute(stmt)
    except Exception as exc:  # noqa: BLE001 - DB adapters differ
        msg = str(exc).lower()
        if ("cannot start a transaction within a transaction" not in msg
                and "transaction is active" not in msg
                and "there is already a transaction in progress" not in msg):
            raise


def make_event_id(address: str, event_type: str, mint: Optional[str],
                  delta: float, signature: Optional[str] = None,
                  slot=None, event_index: Optional[int] = None,
                  observed_at: Optional[float] = None) -> str:
    """Deterministic event identity; stable across restarts and redelivery."""
    try:
        amount = format(float(delta), ".9f")
    except (TypeError, ValueError):
        amount = str(delta)
    payload = json.dumps(
        [str(address), str(event_type), str(mint) if mint else None, amount,
         signature, str(slot) if slot is not None else None, event_index],
        sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _amounts_by_mint(holdings: list) -> tuple[dict, dict]:
    """Return (ui_amounts, raw_amounts) keyed by mint."""
    ui: dict = {}
    raw: dict = {}
    for h in holdings or []:
        if not isinstance(h, dict):
            continue
        mint = h.get("mint")
        if not mint:
            continue
        val = _ui_amount(h)
        if val is not None:
            ui[str(mint)] = ui.get(str(mint), 0.0) + float(val)
        if h.get("amount") is not None:
            raw[str(mint)] = str(h.get("amount"))
    return ui, raw


def detect_copy_signals(current: WalletIntel | dict,
                        previous: Optional[WalletIntel | dict] = None,
                        watchlist: Optional[CopyWatchlist] = None,
                        baseline_ts: Optional[float] = None,
                        max_baseline_age_sec: Optional[float] = 300.0,
                        max_age_sec: Optional[float] = None,
                        max_age: Optional[float] = None,
                        now: Optional[float] = None,
                        db_path=DEFAULT_DB,
                        max_event_age_sec: Optional[float] = None,
                        max_snapshot_gap_sec: Optional[float] = None,
                        **kwargs,
                        ) -> list[CopySignal]:
    """Detect copy signals by comparing two wallet snapshots.

    A signal is raised when the watched wallet shows new activity:
    - new holding appearing (buy)
    - holding disappearing / balance dropping (sell)
    - transaction count increase (transfer / activity)

    Fail-closed: never raises, returns [] on bad input.
    """
    signals: list[CopySignal] = []
    if max_age_sec is not None:
        max_baseline_age_sec = max_age_sec
    if max_age is not None:
        max_baseline_age_sec = max_age
    for key in ("max_baseline_age", "baseline_max_age", "max_baseline_age_sec"):
        if key in kwargs and kwargs[key] is not None:
            max_baseline_age_sec = kwargs[key]
    for key in ("max_event_age", "max_event_age_sec"):
        if key in kwargs and kwargs[key] is not None:
            max_event_age_sec = kwargs[key]
    if max_snapshot_gap_sec is None:
        max_snapshot_gap_sec = kwargs.get("max_snapshot_gap")
    try:
        cur = current.to_dict() if isinstance(current, WalletIntel) \
            else dict(current or {})
    except Exception:  # pragma: no cover - defensive
        return []
    address = cur.get("address")
    if not address:
        return []

    # Only act on watched addresses (when a watchlist is provided).
    if watchlist is not None:
        try:
            watched = set(watchlist.addresses(enabled_only=True))
        except Exception:  # pragma: no cover - fail-closed on watchlist error
            return []
        if address not in watched:
            return []

    # First observation: establish a baseline, never emit buy/sell signals.
    if previous is None:
        return []

    prev = {}
    try:
        prev = previous.to_dict() if isinstance(previous, WalletIntel) \
            else dict(previous or {})
    except Exception:  # pragma: no cover - defensive
        prev = {}

    # Resolve baseline timestamp.
    if baseline_ts is None and isinstance(prev, dict):
        baseline_ts = prev.get("baseline_ts")
    if baseline_ts is None and isinstance(prev, dict):
        baseline_ts = prev.get("timestamp", prev.get("ts"))
    if baseline_ts is None:
        baseline_ts = time.time()

    # Stale baseline -> no signals.
    try:
        nnow = time.time() if now is None else float(now)
        if max_baseline_age_sec is not None:
            if (nnow - float(baseline_ts)) > float(max_baseline_age_sec):
                return []
    except (TypeError, ValueError):
        pass

    # Fail-closed on explicit data-quality / finality.  Legacy snapshots
    # without these fields keep the historical behaviour.
    cur_quality = cur.get("data_quality")
    if cur_quality in (DATA_QUALITY_UNAVAILABLE, DATA_QUALITY_DEGRADED):
        return []
    if prev.get("data_quality") == DATA_QUALITY_UNAVAILABLE:
        return []
    cur_finality = cur.get("finality_status")
    if cur_finality is not None and cur_finality not in (FINALITY_CONFIRMED, "finalized"):
        return []

    nnow = time.time() if now is None else float(now)
    event_ts = cur.get("timestamp", cur.get("ts"))
    if event_ts is None:
        event_ts = cur.get("block_time")
    if max_event_age_sec is not None and event_ts is not None:
        try:
            age = nnow - float(event_ts)
        except (TypeError, ValueError):
            return []
        if age > float(max_event_age_sec) or age < -5.0:
            return []

    # A gap between usable snapshots is not continuity: never invent a delta.
    if cur_quality == DATA_QUALITY_OK and max_snapshot_gap_sec is not None:
        prev_ts = prev.get("ts", prev.get("timestamp"))
        if prev_ts is not None:
            try:
                if nnow - float(prev_ts) > float(max_snapshot_gap_sec):
                    return []
            except (TypeError, ValueError):
                return []

    # A missing holdings list means the provider did not return usable data.
    # Never infer buys/sells/transfers from an unavailable snapshot.
    if not isinstance(cur.get("holdings"), list) or not isinstance(prev.get("holdings"), list):
        return []

    cur_holdings = cur.get("holdings") or []
    prev_holdings = prev.get("holdings") or []
    cur_amounts, cur_raw = _amounts_by_mint(cur_holdings)
    prev_amounts, prev_raw = _amounts_by_mint(prev_holdings)
    cur_mints = {str(h.get("mint")) for h in cur_holdings
                 if isinstance(h, dict) and h.get("mint")}
    prev_mints = {str(h.get("mint")) for h in prev_holdings
                  if isinstance(h, dict) and h.get("mint")}
    signature = cur.get("latest_signature") or cur.get("source_tx")
    slot = cur.get("latest_slot") or cur.get("slot")
    block_time = cur.get("block_time")
    observed_at = event_ts if event_ts is not None else nnow
    common = {
        "source_wallet": address,
        "signature": signature,
        "slot": slot,
        "event_index": 0,
        "block_time": block_time,
        "observed_at": observed_at,
        "finality_status": cur_finality or FINALITY_CONFIRMED,
        "data_quality": cur_quality,
        "normalizer_version": EVENT_VERSION,
        "snapshot_digest": cur.get("snapshot_digest"),
        "source": cur.get("provider"),
        "provenance": "rpc" if cur.get("provider") == SOURCE_RPC else cur.get("provider"),
        "processing_status": "DETECTED",
        "label": (cur.get("labels") or [None])[0] if cur.get("labels") else None,
    }
    eps = 1e-12

    # Per-mint balance deltas: new, increased, reduced and closed positions.
    # Amount-less holdings still show direction (presence changed) but the
    # token amount stays UNKNOWN rather than being guessed.
    for mint in sorted(set(cur_amounts) | set(prev_amounts) | cur_mints | prev_mints):
        before = prev_amounts.get(mint, 0.0)
        after = cur_amounts.get(mint, 0.0)
        has_amount = mint in cur_amounts or mint in prev_amounts
        in_cur, in_prev = mint in cur_mints, mint in prev_mints
        if has_amount:
            delta = after - before
            if abs(delta) <= eps:
                continue
            token_amount = abs(delta)
            reasons = [REASON_BALANCE_DELTA]
        else:
            if in_cur and not in_prev:
                delta, token_amount = 1.0, None
            elif in_prev and not in_cur:
                delta, token_amount = -1.0, None
            else:
                continue
            reasons = [REASON_NO_BALANCE_DATA]
        if delta > 0:
            event_type, action = EVENT_BUY, ACTION_BUY
        elif after <= eps or not in_cur:
            event_type, action = EVENT_CLOSE, ACTION_SELL
        else:
            event_type, action = EVENT_REDUCE, ACTION_SELL
        eid = make_event_id(address, event_type, mint, delta, signature, slot,
                            0, observed_at)
        fields = dict(common)
        fields.update({
            "event_id": eid,
            "event_type": event_type,
            "token_amount": token_amount,
            "input_mint": None,
            "output_mint": None,
            "input_amount_raw": prev_raw.get(mint) if delta < 0 else None,
            "output_amount_raw": cur_raw.get(mint) if delta > 0 else None,
            "source_balance_before": before if has_amount else None,
            "source_balance_after": after if has_amount else None,
            "reason_codes": reasons,
            "raw": {
                k: cur.get(k) for k in ("balance_native", "balance_usd")
            },
        })
        signals.append(CopySignal(
            address=address, token=str(mint), action=action,
            amount_usd=None, source_tx=signature,
            confidence="low", **fields,
        ))

    # Transaction count increase -> activity (transfer / trade).
    # Only emit when both snapshots actually report activity data.
    cur_tx_raw = cur.get("tx_count_24h", None)
    prev_tx_raw = prev.get("tx_count_24h", None)
    if cur_tx_raw is not None and prev_tx_raw is not None:
        try:
            cur_tx = int(cur_tx_raw)
            prev_tx = int(prev_tx_raw)
        except (TypeError, ValueError):
            cur_tx = prev_tx = 0
        if cur_tx > prev_tx:
            delta = cur_tx - prev_tx
            fields = dict(common)
            fields.update({
                "event_id": make_event_id(address, EVENT_TRANSFER, None, delta,
                                          signature, slot, 0, observed_at),
                "event_type": EVENT_TRANSFER,
                "reason_codes": [REASON_TRANSFER],
                "token_amount": None,
                "tx_delta": delta,
            })
            signals.append(CopySignal(
                address=address, token=None, action=ACTION_TRANSFER,
                amount_usd=None, source_tx=signature,
                confidence="low", **fields,
            ))

    return signals


def _ui_amount(h: dict) -> Optional[float]:
    try:
        ua = h.get("ui_amount") or h.get("amount")
        if ua is None:
            return None
        return float(ua)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Signal persistence (additive)
# ---------------------------------------------------------------------------


def _reasons_json(data: dict) -> Optional[str]:
    reasons = data.get("reason_codes")
    if reasons is None:
        return None
    if isinstance(reasons, str):
        return reasons
    try:
        return json.dumps(list(reasons), default=str)
    except (TypeError, ValueError):
        return str(reasons)


def _signal_values(data: dict, sid: str, dedup_key: str, now: float) -> tuple:
    return (
        sid,
        str(data.get("address")),
        data.get("token"),
        data.get("action"),
        _to_float(data.get("amount_usd")),
        _to_float(data.get("token_amount")),
        data.get("source_tx"),
        data.get("slot"),
        _to_float(data.get("observed_price")),
        str(data.get("confidence", "low")),
        data.get("label"),
        float(data.get("ts") or now),
        1 if data.get("copied") else 0,
        data.get("copy_result"),
        data.get("decision"),
        data.get("reason"),
        data.get("paper_trade_id"),
        data.get("baseline_status"),
        dedup_key,
        None if data.get("raw") is None else json.dumps(data["raw"], default=str),
        data.get("event_id"),
        data.get("event_type"),
        data.get("data_quality"),
        data.get("finality_status"),
        _reasons_json(data),
        data.get("normalizer_version", EVENT_VERSION),
        data.get("source_wallet"),
        data.get("signature"),
        data.get("observed_at"),
        data.get("event_index"),
        data.get("snapshot_digest"),
    )


_SIGNAL_COLUMNS = (
    "signal_id, address, token, action, amount_usd, token_amount, "
    "source_tx, slot, observed_price, confidence, label, ts, copied, "
    "copy_result, decision, reason, paper_trade_id, baseline_status, "
    "dedup_key, raw_json, event_id, event_type, data_quality, "
    "finality_status, reason_codes, normalizer_version, source_wallet, "
    "signature, observed_at, event_index, snapshot_digest"
)


def _insert_copy_signal(con, data: dict, sid: str, dedup_key: str,
                        now: float) -> tuple[str, bool]:
    """Insert one signal on an open transaction; returns (signal_id, created)."""
    event_id = data.get("event_id")
    if event_id:
        # New canonical path: event_id is the idempotency key.
        dedup_key = "event:" + str(event_id)
        row = con.execute(
            f"SELECT signal_id FROM {COPY_SIGNALS_TABLE} WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if row is not None:
            return str(row[0]), False
    row = con.execute(
        f"SELECT signal_id FROM {COPY_SIGNALS_TABLE} WHERE dedup_key=?",
        (dedup_key,),
    ).fetchone()
    if row is not None:
        return str(row[0]), False
    placeholders = ", ".join("?" for _ in range(31))
    try:
        con.execute(
            f"INSERT INTO {COPY_SIGNALS_TABLE} ({_SIGNAL_COLUMNS}) "
            f"VALUES ({placeholders})",
            _signal_values(data, sid, dedup_key, now),
        )
    except sqlite3.IntegrityError:
        if not event_id:
            raise
        row = con.execute(
            f"SELECT signal_id FROM {COPY_SIGNALS_TABLE} WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if row is None:
            raise
        return str(row[0]), False
    return sid, True


def record_copy_signal(signal: CopySignal | dict,
                       db_path=DEFAULT_DB) -> str:
    """Persist a copy signal idempotently.  Additive only, never deletes."""
    if isinstance(signal, CopySignal):
        data = signal.to_dict()
    elif isinstance(signal, dict):
        data = dict(signal)
    else:
        raise ValueError("signal must be CopySignal or dict")
    address = data.get("address")
    if not address:
        raise ValueError("address is required")
    now = time.time()
    sid = data.get("signal_id") or str(uuid.uuid4())
    dedup_key = data.get("dedup_key")
    if not dedup_key:
        dedup_key = "{}|{}|{}|{}".format(
            str(address), data.get("token"), data.get("action"),
            data.get("source_tx") or data.get("slot") or data.get("token_amount"))
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _begin_write(con)
        sid, _created = _insert_copy_signal(con, data, sid, dedup_key, now)
        con.commit()
    finally:
        con.close()
    return sid


save_copy_signal = record_copy_signal


def get_copy_signal(signal_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        row = con.execute(
            f"SELECT * FROM {COPY_SIGNALS_TABLE} WHERE signal_id=?", (signal_id,)
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


def list_copy_signals(limit: int = 100, copied: Optional[bool] = None,
                      address: Optional[str] = None,
                      db_path=DEFAULT_DB) -> list[dict]:
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        where = ""
        params: list[Any] = []
        clauses = []
        if copied is not None:
            clauses.append("copied=?")
            params.append(1 if copied else 0)
        if address:
            clauses.append("address=?")
            params.append(str(address))
        if clauses:
            where = " WHERE " + " AND ".join(clauses)
        rows = con.execute(
            f"SELECT * FROM {COPY_SIGNALS_TABLE}{where} ORDER BY ts DESC "
            f"LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def mark_copied(signal_id: str, result: Optional[str] = None,
                db_path=DEFAULT_DB) -> bool:
    """Mark a signal as paper-copied (advisory record only)."""
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        cur = con.execute(
            f"UPDATE {COPY_SIGNALS_TABLE} SET copied=1, copy_result=? WHERE signal_id=?",
            (result, signal_id),
        )
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


def copy_summary(db_path=DEFAULT_DB) -> dict:
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        total = con.execute(
            f"SELECT COUNT(*) FROM {COPY_SIGNALS_TABLE}").fetchone()[0]
        copied = con.execute(
            f"SELECT COUNT(*) FROM {COPY_SIGNALS_TABLE} WHERE copied=1"
        ).fetchone()[0]
        by_action = {}
        for r in con.execute(
            f"SELECT action, COUNT(*) FROM {COPY_SIGNALS_TABLE} GROUP BY action"
        ):
            by_action[r[0]] = r[1]
        by_conf = {}
        for r in con.execute(
            f"SELECT confidence, COUNT(*) FROM {COPY_SIGNALS_TABLE} GROUP BY confidence"
        ):
            by_conf[r[0]] = r[1]
        watchlist = con.execute(
            f"SELECT COUNT(*) FROM {COPY_WATCHLIST_TABLE} WHERE enabled=1"
        ).fetchone()[0]
        latest = con.execute(
            f"SELECT * FROM {COPY_SIGNALS_TABLE} ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        return {
            "total_signals": total,
            "copied_signals": copied,
            "watchlist_enabled": watchlist,
            "by_action": by_action,
            "by_confidence": by_conf,
            "latest": dict(latest) if latest else None,
        }
    finally:
        con.close()


def get_copy_checkpoint(address: Optional[str] = None,
                        db_path=DEFAULT_DB) -> Optional[dict]:
    """Return the durable checkpoint for a wallet (or the global scope)."""
    key = f"wallet:{address}" if address else "global"
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        row = con.execute(
            f"SELECT * FROM {COPY_MODULE_STATE_TABLE} WHERE state_key=?",
            (key,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        con.close()


def list_copy_events(address: Optional[str] = None,
                     event_type: Optional[str] = None,
                     limit: int = 100, db_path=DEFAULT_DB) -> list[dict]:
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        clauses, params = [], []
        if address:
            clauses.append("address=?")
            params.append(str(address))
        if event_type:
            clauses.append("event_type=?")
            params.append(str(event_type))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = con.execute(
            f"SELECT * FROM {COPY_EVENTS_TABLE}{where} "
            f"ORDER BY observed_at DESC, event_id DESC LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _audit(con, ts: float, action: str, address: Optional[str],
           event_id: Optional[str] = None, signal_id: Optional[str] = None,
           reason_codes=None, detail: Optional[dict] = None,
           scope: Optional[str] = None, actor: str = "copy_engine") -> None:
    con.execute(
        f"""INSERT INTO {COPY_AUDIT_TABLE}
           (audit_id, ts, event_id, signal_id, address, action, scope, actor,
            reason_codes, detail, schema_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()), ts, event_id, signal_id, address, str(action),
            scope, actor, _reasons_json({"reason_codes": reason_codes})
            if reason_codes is not None else None,
            None if detail is None else json.dumps(detail, default=str),
            EVENT_VERSION,
        ),
    )


def _insert_copy_event(con, sig: dict, ts: float) -> bool:
    eid = sig.get("event_id")
    if not eid:
        return False
    row = con.execute(
        f"SELECT event_id FROM {COPY_EVENTS_TABLE} WHERE event_id=?", (eid,)
    ).fetchone()
    if row is not None:
        return False
    reasons = sig.get("reason_codes")
    con.execute(
        f"""INSERT INTO {COPY_EVENTS_TABLE}
           (event_id, address, source_wallet, signature, slot, event_index,
            block_time, observed_at, finality_status, event_type, input_mint,
            output_mint, input_amount_raw, output_amount_raw, token_amount,
            data_quality, normalizer_version, reason_codes, processing_status,
            source, provenance, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(eid), str(sig.get("address")), sig.get("source_wallet"),
            sig.get("signature"), sig.get("slot"), sig.get("event_index", 0),
            _to_float(sig.get("block_time")),
            float(sig.get("observed_at") or sig.get("ts") or ts),
            sig.get("finality_status"), sig.get("event_type"),
            sig.get("input_mint"), sig.get("output_mint"),
            sig.get("input_amount_raw"), sig.get("output_amount_raw"),
            _to_float(sig.get("token_amount")), sig.get("data_quality"),
            int(sig.get("normalizer_version") or EVENT_VERSION),
            _reasons_json(sig), "RECORDED", sig.get("source"),
            sig.get("provenance"), ts,
        ),
    )
    return True


def record_copy_batch(current: WalletIntel | dict,
                      signals: Optional[list] = None,
                      db_path=DEFAULT_DB,
                      mark_signal_ids: Optional[list[str]] = None,
                      audit_scope: Optional[str] = "copy_tick",
                      now: Optional[float] = None,
                      persist_snapshot: bool = True) -> dict:
    """Atomically persist events, signals, snapshot, audit and checkpoint.

    Nothing is committed if any step fails: a crash between the event write
    and the checkpoint leaves both uncommitted, so recovery can safely replay
    the same source transaction (event_id makes the replay idempotent).
    """
    if isinstance(current, WalletIntel):
        data = current.to_dict()
    elif isinstance(current, dict):
        data = dict(current)
    else:
        raise ValueError("current must be WalletIntel or dict")
    address = data.get("address")
    if not address:
        raise ValueError("address is required")
    ts = time.time() if now is None else float(now)
    result = {
        "address": str(address), "signal_ids": [], "event_ids": [],
        "snapshot_id": None, "checkpoint_advanced": False,
        "checkpoint_held_reason": None, "committed": False,
    }
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _ensure_wallet_table(con)
        _begin_write(con)
        created_events = 0
        for sig in signals or []:
            sdata = sig.to_dict() if isinstance(sig, CopySignal) else dict(sig)
            sid, created = _insert_copy_signal(
                con, sdata, sdata.get("signal_id") or str(uuid.uuid4()),
                sdata.get("dedup_key") or "", ts)
            result["signal_ids"].append(sid)
            if sdata.get("event_id"):
                result["event_ids"].append(str(sdata["event_id"]))
            if created and _insert_copy_event(con, sdata, ts):
                created_events += 1
            if created:
                _audit(con, ts, "SIGNAL_RECORDED", str(address),
                       event_id=sdata.get("event_id"), signal_id=sid,
                       reason_codes=sdata.get("reason_codes"), scope=audit_scope,
                       detail={"action": sdata.get("action"),
                               "event_type": sdata.get("event_type")})
        marked = 0
        for target in mark_signal_ids or []:
            # Integer targets are indexes into this batch's persisted ids;
            # this keeps replay marking idempotent even when the in-memory
            # CopySignal was regenerated with a fresh provisional id.
            if isinstance(target, int) and 0 <= target < len(result["signal_ids"]):
                sid = result["signal_ids"][target]
            else:
                sid = str(target)
            cur = con.execute(
                f"UPDATE {COPY_SIGNALS_TABLE} "
                f"SET copied=1, copy_result='paper_advisory' WHERE signal_id=?",
                (sid,),
            )
            marked += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        quality = data.get("data_quality")
        # UNAVAILABLE snapshots are recorded for audit but never become a
        # baseline and never advance the checkpoint.
        if persist_snapshot:
            result["snapshot_id"] = _insert_wallet_snapshot(
                con, data, now=ts, write_baseline=(quality == DATA_QUALITY_OK))
        finality = data.get("finality_status")
        held = None
        if quality != DATA_QUALITY_OK:
            held = REASON_DATA_UNAVAILABLE if quality == DATA_QUALITY_UNAVAILABLE \
                else REASON_DATA_DEGRADED
        elif finality is not None and finality not in (FINALITY_CONFIRMED, "finalized"):
            held = REASON_FINALITY_UNKNOWN
        key = f"wallet:{address}"
        row = con.execute(
            f"SELECT checkpoint_ts FROM {COPY_MODULE_STATE_TABLE} "
            f"WHERE state_key=?", (key,),
        ).fetchone()
        old_ts = None
        if row is not None:
            try:
                old_ts = float(row[0])
            except (TypeError, ValueError):
                old_ts = None
        candidate = _to_float(data.get("timestamp") or data.get("ts")) or ts
        if held is None and (old_ts is None or candidate >= old_ts):
            con.execute(
                f"""INSERT INTO {COPY_MODULE_STATE_TABLE}
                   (state_key, address, checkpoint_ts, checkpoint_slot,
                    checkpoint_signature, status, detail, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(state_key) DO UPDATE SET
                     checkpoint_ts=excluded.checkpoint_ts,
                     checkpoint_slot=excluded.checkpoint_slot,
                     checkpoint_signature=excluded.checkpoint_signature,
                     status=excluded.status, detail=excluded.detail,
                     updated_at=excluded.updated_at""",
                (key, str(address), candidate, data.get("latest_slot"),
                 data.get("latest_signature"), "OK",
                 json.dumps({"events": created_events, "signals": len(result["signal_ids"]),
                             "marked": marked}, default=str), ts),
            )
            result["checkpoint_advanced"] = True
        else:
            reason = held or REASON_CHECKPOINT_HELD
            result["checkpoint_held_reason"] = reason
            con.execute(
                f"""INSERT INTO {COPY_MODULE_STATE_TABLE}
                   (state_key, address, checkpoint_ts, checkpoint_slot,
                    checkpoint_signature, status, detail, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(state_key) DO UPDATE SET
                     status=excluded.status, detail=excluded.detail,
                     updated_at=excluded.updated_at""",
                (key, str(address), old_ts, data.get("latest_slot"),
                 data.get("latest_signature"), "HELD",
                 json.dumps({"reason": reason}, default=str), ts),
            )
        _audit(con, ts, "CHECKPOINT_ADVANCED" if result["checkpoint_advanced"]
               else "CHECKPOINT_HELD", str(address),
               reason_codes=None if held is None else [held],
               scope=audit_scope,
               detail={"checkpoint_ts": candidate if result["checkpoint_advanced"] else old_ts,
                       "reason": result["checkpoint_held_reason"],
                       "signals": len(result["signal_ids"])})
        con.commit()
        result["committed"] = True
    except Exception:
        try:
            con.rollback()
        except Exception:  # pragma: no cover - defensive
            pass
        raise
    finally:
        con.close()
    return result


def _to_float(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out != float("inf") and out != float("-inf") else None


# ---------------------------------------------------------------------------
# Copy decisions and sizing (advisory only - risk authority stays in Engine)
# ---------------------------------------------------------------------------


class CopyDecision(dict):
    """Auditable result of the copy decision engine.

    A decision contains a *proposal* only. Approval comes from the central
    Risk Engine via an injected authorizer, never from this object.
    """

    def __init__(self, decision: str, **fields):
        super().__init__()
        self["decision_id"] = fields.pop("decision_id", str(uuid.uuid4()))
        self["decision"] = decision
        self["rules_version"] = DECISION_VERSION
        self["risk_approved"] = False
        self["reason_codes"] = []
        for key, value in fields.items():
            self[key] = value
        self.__dict__.update(self)

    def to_dict(self) -> dict:
        return dict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), allow_nan=False, default=str)

    def __getattr__(self, name):
        if name in self:
            return self[name]
        raise AttributeError(name)


def _decision_reason(value) -> Optional[str]:
    reasons = value.get("reason_codes") if isinstance(value, dict) else None
    if reasons is None:
        return None
    try:
        return json.dumps(list(reasons), default=str)
    except (TypeError, ValueError):
        return str(reasons)


def record_copy_decision(decision: CopyDecision | dict,
                         db_path=DEFAULT_DB) -> str:
    """Persist one decision idempotently (event_id is the unique key)."""
    data = decision.to_dict() if isinstance(decision, CopyDecision) else dict(decision)
    did = data.get("decision_id") or str(uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _begin_write(con)
        eid = data.get("event_id")
        if eid:
            row = con.execute(
                f"SELECT decision_id FROM {COPY_DECISIONS_TABLE} WHERE event_id=?",
                (str(eid),),
            ).fetchone()
            if row is not None:
                if data.get("decision") in (DECISION_COPY_SELL, DECISION_COPY_PARTIAL_SELL):
                    # Ponowiona sprzedaż: ten sam wiersz, nowy wynik (patrz missed_exits).
                    con.execute(
                        f"""UPDATE {COPY_DECISIONS_TABLE} SET decision=?, amount_raw=?, quote_id=?,
                            quote_age_ms=?, price_impact_pct=?, risk_approved=?, risk_result=?,
                            reason_codes=? WHERE decision_id=? AND decision NOT IN (?,?)""",
                        (str(data["decision"]), str(data.get("amount_raw")), data.get("quote_id"),
                         _to_float(data.get("quote_age_ms")), _to_float(data.get("price_impact_pct")),
                         1 if data.get("risk_approved") else 0,
                         json.dumps(data.get("risk_result"), default=str),
                         _decision_reason(data), str(row[0]),
                         DECISION_COPY_SELL, DECISION_COPY_PARTIAL_SELL))
                    con.commit()
                return str(row[0])
        try:
            con.execute(
                f"""INSERT INTO {COPY_DECISIONS_TABLE}
                    (decision_id, signal_id, event_id, address, token, decision,
                     mode, sizing_policy, amount_raw, quote_id, quote_age_ms,
                     price_impact_pct, risk_approved, risk_result, reason_codes,
                     rules_version, input_snapshot, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    did, data.get("signal_id"), eid, data.get("address"),
                    data.get("token"), str(data.get("decision")),
                    str(data.get("mode", MODE_PAPER)), data.get("sizing_policy"),
                    str(data["amount_raw"]) if data.get("amount_raw") is not None else None,
                    data.get("quote_id"), _to_float(data.get("quote_age_ms")),
                    _to_float(data.get("price_impact_pct")),
                    1 if data.get("risk_approved") else 0,
                    None if data.get("risk_result") is None
                    else json.dumps(data["risk_result"], default=str),
                    _decision_reason(data),
                    int(data.get("rules_version") or DECISION_VERSION),
                    None if data.get("input_snapshot") is None
                    else json.dumps(data["input_snapshot"], default=str),
                    float(data.get("created_at") or time.time()),
                ),
            )
        except sqlite3.IntegrityError:
            if not eid:
                raise
            row = con.execute(
                f"SELECT decision_id FROM {COPY_DECISIONS_TABLE} WHERE event_id=?",
                (str(eid),),
            ).fetchone()
            if row is None:
                raise
            return str(row[0])
        try:
            _audit(
                con, float(data.get("created_at") or time.time()),
                "COPY_DECISION", data.get("address"), eid,
                data.get("signal_id"), data.get("reason_codes"),
                {"decision": data.get("decision"), "mode": data.get("mode"),
                 "amount_raw": data.get("amount_raw"),
                 "risk_approved": bool(data.get("risk_approved"))},
                scope="copy_decision", actor="copy_decision_engine",
            )
        except Exception:  # audit failure must not corrupt the decision record
            pass
        con.commit()
    finally:
        con.close()
    return did


def list_copy_decisions(limit: int = 100, address: Optional[str] = None,
                        decision: Optional[str] = None,
                        db_path=DEFAULT_DB) -> list[dict]:
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        clauses, params = [], []
        if address:
            clauses.append("address=?")
            params.append(str(address))
        if decision:
            clauses.append("decision=?")
            params.append(str(decision))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = con.execute(
            f"SELECT * FROM {COPY_DECISIONS_TABLE}{where} "
            f"ORDER BY created_at DESC LIMIT ?", (*params, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _quote_get(quote, key: str, default=None):
    if quote is None:
        return default
    if isinstance(quote, dict):
        return quote.get(key, default)
    return getattr(quote, key, default)


def _sol_to_raw(amount_sol) -> Optional[int]:
    value = _to_float(amount_sol)
    if value is None or value <= 0:
        return None
    raw = int(value * LAMPORTS_PER_SOL)
    return raw if raw > 0 else None


def plan_copy_size(signal: CopySignal | dict,
                   policy: str = SIZING_FIXED_AMOUNT,
                   context: Optional[dict] = None,
                   position: Optional[dict] = None,
                   fixed_sol: float = DEFAULT_COPY_FIXED_SOL,
                   source_ratio: float = DEFAULT_COPY_SOURCE_RATIO,
                   portfolio_percent: float = DEFAULT_COPY_PORTFOLIO_PERCENT
                   ) -> dict:
    """Build a sizing *proposal* for one event; never approves it.

    Returns a dict with ``amount_raw`` / input_mint / output_mint on success,
    or ``error`` plus reason codes when data is missing or inconsistent.
    """
    sig = signal.to_dict() if isinstance(signal, CopySignal) else dict(signal or {})
    ctx = dict(context or {})
    etype = str(sig.get("event_type") or "")
    if etype not in COPYABLE_EVENTS:
        return {"error": REASON_UNSUPPORTED_EVENT,
                "reason_codes": [REASON_UNSUPPORTED_EVENT]}
    mint = sig.get("token")
    if not mint:
        return {"error": REASON_NO_SIZING_DATA,
                "reason_codes": [REASON_NO_SIZING_DATA]}

    is_buy = etype == EVENT_BUY
    if not is_buy:
        pos = dict(position or {})
        qty_raw = pos.get("qty_raw", pos.get("amount_raw"))
        try:
            qty_raw = int(qty_raw)
        except (TypeError, ValueError):
            qty_raw = 0
        if qty_raw <= 0:
            return {"error": REASON_NO_POSITION,
                    "reason_codes": [REASON_NO_POSITION]}
        before = _to_float(sig.get("source_balance_before"))
        delta = _to_float(sig.get("token_amount"))
        if etype == EVENT_CLOSE:
            fraction = 1.0
        elif before is not None and before > 0 and delta is not None and delta > 0:
            fraction = min(1.0, delta / before)
        else:
            # No reliable source proportion: never guess a sell size.
            return {"error": REASON_NO_SIZING_DATA,
                    "reason_codes": [REASON_NO_SIZING_DATA]}
        amount_raw = min(qty_raw, max(1, int(qty_raw * fraction)))
        return {
            "amount_raw": amount_raw, "input_mint": str(mint),
            "output_mint": SOL_MINT, "fraction": fraction,
            "decision": (DECISION_COPY_SELL if fraction >= 0.999999
                         else DECISION_COPY_PARTIAL_SELL),
            "reason_codes": [REASON_BALANCE_DELTA],
        }

    policy = str(policy or SIZING_FIXED_AMOUNT)
    if policy not in SIZING_POLICIES:
        return {"error": REASON_NO_SIZING_DATA,
                "reason_codes": [REASON_NO_SIZING_DATA]}
    if policy == SIZING_FIXED_AMOUNT:
        amount_sol = fixed_sol
    elif policy == SIZING_SOURCE_RATIO:
        source_usd = _to_float(sig.get("amount_usd"))
        sol_usd = _to_float(ctx.get("sol_usd"))
        if source_usd is None or not sol_usd or sol_usd <= 0:
            return {"error": REASON_NO_SIZING_DATA,
                    "reason_codes": [REASON_NO_SIZING_DATA]}
        amount_sol = source_usd * float(source_ratio) / sol_usd
    else:
        capital_sol = _to_float(ctx.get("copy_capital_sol"))
        if capital_sol is None or capital_sol <= 0:
            return {"error": REASON_NO_SIZING_DATA,
                    "reason_codes": [REASON_NO_SIZING_DATA]}
        if policy == SIZING_PORTFOLIO_PERCENT:
            amount_sol = capital_sol * float(portfolio_percent)
        else:  # RISK_BASED: risk budget, still bounded by the central engine.
            budget_usd = _to_float(ctx.get("risk_budget_usd"))
            sol_usd = _to_float(ctx.get("sol_usd"))
            amount_sol = fixed_sol
            if budget_usd is not None and sol_usd and sol_usd > 0:
                amount_sol = min(amount_sol, budget_usd / sol_usd)
    amount_raw = _sol_to_raw(amount_sol)
    if amount_raw is None:
        return {"error": REASON_NO_SIZING_DATA,
                "reason_codes": [REASON_NO_SIZING_DATA]}
    return {
        "amount_raw": amount_raw, "input_mint": SOL_MINT,
        "output_mint": str(mint), "fraction": None,
        "decision": DECISION_COPY_BUY, "reason_codes": [],
    }


class CopyDecisionEngine:
    """Turns detected events + Jupiter quotes into risk-gated proposals.

    It does not sign, send, or authorise anything. Every copyable event must
    pass ``risk_authorizer`` (the central Risk Engine) before a COPY_* decision
    is emitted. Without an authorizer the result is always REJECT_RISK.
    """

    def __init__(self, risk_authorizer: Optional[Callable] = None,
                 quote_client=None, db_path=DEFAULT_DB, mode: str = MODE_PAPER,
                 policy: str = SIZING_FIXED_AMOUNT,
                 fixed_sol: float = DEFAULT_COPY_FIXED_SOL,
                 source_ratio: float = DEFAULT_COPY_SOURCE_RATIO,
                 portfolio_percent: float = DEFAULT_COPY_PORTFOLIO_PERCENT,
                 max_quote_age_sec: float = DEFAULT_COPY_MAX_QUOTE_AGE_SEC,
                 max_price_impact_pct: float = DEFAULT_COPY_MAX_PRICE_IMPACT_PCT,
                 max_event_age_sec: float = DEFAULT_MAX_EVENT_AGE_SEC):
        self.risk_authorizer = risk_authorizer
        self.quote_client = quote_client
        self.db_path = db_path
        self.mode = str(mode)
        self.policy = str(policy)
        self.fixed_sol = float(fixed_sol)
        self.source_ratio = float(source_ratio)
        self.portfolio_percent = float(portfolio_percent)
        self.max_quote_age_sec = float(max_quote_age_sec)
        self.max_price_impact_pct = float(max_price_impact_pct)
        self.max_event_age_sec = float(max_event_age_sec)

    def plan(self, signal, context=None, position=None) -> dict:
        return plan_copy_size(
            signal, policy=self.policy, context=context, position=position,
            fixed_sol=self.fixed_sol, source_ratio=self.source_ratio,
            portfolio_percent=self.portfolio_percent,
        )

    def _fetch_quote(self, plan: dict, slippage_bps=None, client=None):
        client = client if client is not None else self.quote_client
        if client is None:
            return None
        try:
            return client.quote(
                plan["input_mint"], plan["output_mint"], plan["amount_raw"],
                slippage_bps=slippage_bps,
                max_price_impact_pct=self.max_price_impact_pct,
            )
        except Exception:
            return None

    def _stale(self, sig, ts, ctx):
        if ctx.get("late_exit"):        # spóźniona sprzedaż jest lepsza niż żadna
            return False
        observed = _to_float(sig.get("observed_at") or sig.get("ts") or sig.get("block_time"))
        return observed is not None and ts - observed > self.max_event_age_sec

    def _decide_core(self, signal, quote=None, position=None, context=None,
                     plan: Optional[dict] = None, now: Optional[float] = None
                     ) -> CopyDecision:
        sig = signal.to_dict() if isinstance(signal, CopySignal) else dict(signal or {})
        ctx = dict(context or {})
        ts = float(now if now is not None else time.time())
        base = {
            "signal_id": sig.get("signal_id"), "event_id": sig.get("event_id"),
            "address": sig.get("address"), "token": sig.get("token"),
            "mode": self.mode, "sizing_policy": self.policy,
            "created_at": ts, "input_snapshot": {
                "event_type": sig.get("event_type"),
                "signature": sig.get("signature"),
                "observed_at": sig.get("observed_at"),
                "token_amount": sig.get("token_amount"),
                "source_balance_before": sig.get("source_balance_before"),
                "data_quality": sig.get("data_quality"),
                "finality_status": sig.get("finality_status"),
                "context_keys": sorted(ctx.keys()),
            },
        }
        wallet_status = str(ctx.get("wallet_status") or "ACTIVE").upper()
        if wallet_status in ("PAUSED", "DISABLED"):
            return CopyDecision(
                DECISION_IGNORE, **base,
                reason_codes=[REASON_WALLET_PAUSED])
        if str(self.mode).upper() == MODE_LIVE:
            return CopyDecision(
                DECISION_REJECT_RISK, **base,
                reason_codes=[REASON_LIVE_DISABLED])
        if str(self.mode).upper() != MODE_PAPER:
            return CopyDecision(
                DECISION_REJECT_RISK, **base,
                reason_codes=[REASON_NO_RISK_AUTHORIZER])
        if sig.get("event_type") not in COPYABLE_EVENTS:
            return CopyDecision(
                DECISION_REJECT_UNSUPPORTED_EVENT, **base,
                reason_codes=[REASON_UNSUPPORTED_EVENT])
        if sig.get("data_quality") == DATA_QUALITY_UNAVAILABLE \
                or sig.get("data_quality") == DATA_QUALITY_DEGRADED:
            return CopyDecision(
                DECISION_WAIT_FOR_DATA, **base,
                reason_codes=[REASON_DATA_UNAVAILABLE])
        if sig.get("finality_status") not in (FINALITY_CONFIRMED, "finalized"):
            return CopyDecision(
                DECISION_WAIT_FOR_DATA, **base,
                reason_codes=[REASON_FINALITY_UNKNOWN])
        if self._stale(sig, ts, ctx):
            return CopyDecision(
                DECISION_REJECT_STALE, **base,
                reason_codes=[REASON_STALE_EVENT])

        sizing = plan if plan is not None else self.plan(
            sig, context=ctx, position=position)
        if not isinstance(sizing, dict) or sizing.get("error"):
            return CopyDecision(
                DECISION_WAIT_FOR_DATA, **base,
                reason_codes=list(sizing.get("reason_codes", [])
                                  if isinstance(sizing, dict) else []))
        if quote is None:
            return CopyDecision(
                DECISION_WAIT_FOR_DATA, **base,
                reason_codes=[REASON_NO_QUOTE])

        reasons: list[str] = []
        status = str(_quote_get(quote, "status", ""))
        if status != "OK" or not _quote_get(quote, "acceptable", False):
            reasons.append(REASON_NO_QUOTE)
            reasons.extend([str(r) for r in (_quote_get(quote, "reason_codes") or [])])
        try:
            age_ms = float(_quote_get(quote, "quote_age_ms", 0) or 0)
        except (TypeError, ValueError):
            age_ms = 0.0
        if age_ms > self.max_quote_age_sec * 1000:
            reasons.append(REASON_QUOTE_STALE)
        for key in ("amount_raw", "input_mint", "output_mint"):
            if str(_quote_get(quote, key)) != str(sizing[key]):
                reasons.append(REASON_QUOTE_MISMATCH)
                break
        impact = _to_float(_quote_get(quote, "price_impact_pct"))
        if impact is not None and abs(impact) > self.max_price_impact_pct:
            reasons.append(REASON_PRICE_IMPACT)
        base.update({
            "quote_id": _quote_get(quote, "quote_id"),
            "quote_age_ms": age_ms, "price_impact_pct": impact,
            "amount_raw": str(sizing["amount_raw"]),
            "sizing": {k: v for k, v in sizing.items() if k != "reason_codes"},
        })
        if reasons:
            return CopyDecision(DECISION_WAIT_FOR_DATA, **base, reason_codes=reasons)

        # Only the SOL leg is denominated in lamports.
        lamports = sizing["amount_raw"]
        if sizing["output_mint"] == SOL_MINT:
            try:
                lamports = int(_quote_get(quote, "out_amount_raw"))
            except (TypeError, ValueError, OverflowError):
                lamports = 0
            if lamports <= 0 or lamports >= 2**64:
                return CopyDecision(DECISION_WAIT_FOR_DATA, **base, reason_codes=[REASON_NO_QUOTE])
        proposal = {
            "signal": sig, "event_id": sig.get("event_id"),
            "address": sig.get("address"), "token": sig.get("token"),
            "amount_raw": sizing["amount_raw"],
            "amount_sol": lamports / LAMPORTS_PER_SOL,
            "input_mint": sizing["input_mint"],
            "output_mint": sizing["output_mint"],
            "fraction": sizing.get("fraction"),
            "quote": quote, "mode": self.mode,
            "price_impact_pct": impact, "quote_age_ms": age_ms,
        }
        if self.risk_authorizer is None:
            return CopyDecision(DECISION_REJECT_RISK, **base,
                                reason_codes=[REASON_NO_RISK_AUTHORIZER])
        try:
            risk = self.risk_authorizer(proposal, mode=self.mode)
        except Exception as exc:  # fail-closed on authorizer errors
            risk = {"approved": False, "reason_codes": ["RISK_AUTHORIZER_ERROR"],
                    "error": type(exc).__name__}
        risk = dict(risk or {})
        base["risk_result"] = risk
        base["risk_approved"] = bool(risk.get("approved") is True)
        if not base["risk_approved"]:
            codes = [REASON_RISK_REJECTED]
            codes.extend(str(r) for r in (risk.get("reason_codes") or []))
            return CopyDecision(DECISION_REJECT_RISK, **base, reason_codes=codes)
        return CopyDecision(str(sizing["decision"]), **base,
                            reason_codes=list(sizing.get("reason_codes") or []))

    def decide(self, signal, quote=None, position=None, context=None,
               plan: Optional[dict] = None, now: Optional[float] = None
               ) -> CopyDecision:
        """Decide one signal and persist the result (including rejections)."""
        decision = self._decide_core(
            signal, quote=quote, position=position, context=context,
            plan=plan, now=now)
        try:
            decision["decision_id"] = record_copy_decision(
                decision, db_path=self.db_path)
            if hasattr(decision, "__dict__"):
                decision.__dict__["decision_id"] = decision["decision_id"]
        except Exception:  # pragma: no cover - fail closed on persistence
            decision["decision"] = DECISION_REJECT_RISK
            decision["risk_approved"] = False
            decision.__dict__.update(decision)
            reason = "DECISION_PERSIST_FAILED"
            codes = list(decision.get("reason_codes") or [])
            if reason not in codes:
                codes.append(reason)
            decision["reason_codes"] = codes
            if hasattr(decision, "__dict__"):
                decision.__dict__["reason_codes"] = codes
        return decision

    def decide_signals(self, signals, context=None, positions=None,
                       quote_client=None, now=None) -> list[CopyDecision]:
        """Decide a batch and persist every result, including rejections."""
        ctx = dict(context or {})
        out: list[CopyDecision] = []
        client = quote_client if quote_client is not None else self.quote_client
        for sig in signals or []:
            s = sig.to_dict() if isinstance(sig, CopySignal) else dict(sig or {})
            pos_map = positions or {}
            position = pos_map.get(s.get("token"))
            plan = self.plan(s, context=ctx, position=position)
            quote = None
            # Recheck inside decide after a potentially slow quote.
            if not plan.get("error") and not self._stale(s, time.time() if now is None else now, ctx):
                if client is not None:
                    quote = self._fetch_quote(plan, ctx.get("slippage_bps"), client=client)
                else:
                    quote = ctx.get("quotes", {}).get(s.get("event_id"))
            decision = self.decide(s, quote=quote, position=position,
                                   context=ctx, plan=plan, now=now)
            # decide already persists once. Keep the quote in memory for PAPER.
            decision["quote"] = (quote.to_dict() if hasattr(quote, "to_dict")
                                 else dict(quote or {}))
            decision.__dict__["quote"] = decision["quote"]
            out.append(decision)
        return out


# ---------------------------------------------------------------------------
# Paper copy execution (advisory only - never executes real trades)
# ---------------------------------------------------------------------------


class CopyTrader:
    """Paper copy-trading engine.

    Watches configured wallets, detects signals, and (optionally) records paper
    copies.  Never signs or sends transactions.
    """

    def __init__(self, watchlist: Optional[CopyWatchlist] = None,
                 db_path=DEFAULT_DB, auto_copy: bool = DEFAULT_COPY_ENABLED,
                 max_position_usd: float = DEFAULT_COPY_MAX_POSITION_USD,
                 slippage_bps: float = DEFAULT_COPY_SLIPPAGE_BPS,
                 confidence_min: str = DEFAULT_COPY_CONFIDENCE_MIN):
        self.watchlist = watchlist or CopyWatchlist(db_path=db_path)
        self.db_path = db_path
        self.auto_copy = bool(auto_copy)
        self.max_position_usd = float(max_position_usd)
        self.slippage_bps = float(slippage_bps)
        self.confidence_min = confidence_min
        self._lock = threading.Lock()
        self.last_batch_result: Optional[dict] = None

    def check_wallet(self, current: WalletIntel | dict,
                     previous: Optional[WalletIntel | dict] = None,
                     baseline_ts: Optional[float] = None,
                     max_baseline_age_sec: Optional[float] = None,
                     max_age_sec: Optional[float] = None,
                     max_age: Optional[float] = None,
                     now: Optional[float] = None,
                     **kwargs,
                     ) -> list[CopySignal]:
        """Run detection on one wallet snapshot pair; persist + optionally copy."""
        if max_age_sec is not None:
            max_baseline_age_sec = max_age_sec
        if max_age is not None:
            max_baseline_age_sec = max_age
        for key in ("max_baseline_age", "baseline_max_age", "max_baseline_age_sec"):
            if key in kwargs and kwargs[key] is not None:
                max_baseline_age_sec = kwargs[key]
        if max_baseline_age_sec is None:
            max_baseline_age_sec = 300.0
        signals = detect_copy_signals(
            current, previous, watchlist=self.watchlist,
            baseline_ts=baseline_ts,
            max_baseline_age_sec=max_baseline_age_sec,
            now=now, db_path=self.db_path)
        with self._lock:
            for sig in signals:
                try:
                    # Use the persisted id: a replay may return an existing id.
                    sid = record_copy_signal(sig, db_path=self.db_path)
                except Exception:  # pragma: no cover - persistence must not break
                    continue
                if self.auto_copy and self._should_copy(sig):
                    try:
                        mark_copied(sid, result="paper_advisory",
                                    db_path=self.db_path)
                    except Exception:  # pragma: no cover - defensive
                        pass
        return signals

    def check_wallet_atomic(self, current: WalletIntel | dict,
                            previous: Optional[WalletIntel | dict] = None,
                            baseline_ts: Optional[float] = None,
                            max_baseline_age_sec: Optional[float] = None,
                            max_event_age_sec: Optional[float] = None,
                            max_snapshot_gap_sec: Optional[float] = None,
                            now: Optional[float] = None,
                            persist_snapshot: bool = True,
                            **kwargs,
                            ) -> list[CopySignal]:
        """Detect and persist one wallet update as a single atomic batch.

        Signals, canonical events, the wallet snapshot, audit entries and the
        checkpoint either all commit or none do.  This is the entry point used
        by the production copy tick.
        """
        if max_age_sec := kwargs.pop("max_age_sec", None):
            max_baseline_age_sec = max_age_sec
        if max_age := kwargs.pop("max_age", None):
            max_baseline_age_sec = max_age
        for key in ("max_baseline_age", "baseline_max_age", "max_baseline_age_sec"):
            if key in kwargs and kwargs[key] is not None:
                max_baseline_age_sec = kwargs[key]
        if max_baseline_age_sec is None:
            max_baseline_age_sec = 300.0
        if max_event_age_sec is None:
            max_event_age_sec = DEFAULT_MAX_EVENT_AGE_SEC
        if max_snapshot_gap_sec is None:
            max_snapshot_gap_sec = DEFAULT_MAX_SNAPSHOT_GAP_SEC
        signals = detect_copy_signals(
            current, previous, watchlist=self.watchlist,
            baseline_ts=baseline_ts,
            max_baseline_age_sec=max_baseline_age_sec,
            max_event_age_sec=max_event_age_sec,
            max_snapshot_gap_sec=max_snapshot_gap_sec,
            now=now, db_path=self.db_path)
        with self._lock:
            mark_indexes = [i for i, s in enumerate(signals)
                            if self.auto_copy and self._should_copy(s)]
            result = record_copy_batch(
                current, signals, db_path=self.db_path,
                mark_signal_ids=mark_indexes, now=now,
                persist_snapshot=persist_snapshot)
            self.last_batch_result = result
        # Expose the persisted id, which may be an existing row on replay.
        for idx, sig in enumerate(signals):
            if idx < len(result["signal_ids"]):
                sid = result["signal_ids"][idx]
                sig["signal_id"] = sid
                # CopySignal mirrors keys into __dict__; keep both in sync.
                if hasattr(sig, "__dict__"):
                    sig.__dict__["signal_id"] = sid
        return signals

    def _should_copy(self, sig: CopySignal | dict) -> bool:
        conf = sig.get("confidence") if isinstance(sig, dict) else sig.confidence
        order = {"unknown": 0, "low": 1, "medium": 2, "high": 3}
        return order.get(str(conf), 0) >= order.get(self.confidence_min, 0)

    def add_watch(self, address: str, label: str = LABEL_SMART_MONEY,
                  enabled: bool = True, note: Optional[str] = None) -> str:
        return self.watchlist.add(address, label=label, enabled=enabled, note=note)

    def remove_watch(self, address: str) -> bool:
        return self.watchlist.remove(address)

    def list_watch(self, enabled_only: bool = False) -> list[dict]:
        return self.watchlist.get_entries(enabled_only=enabled_only)

    def list_signals(self, limit: int = 100, copied: Optional[bool] = None,
                     address: Optional[str] = None) -> list[dict]:
        return list_copy_signals(limit=limit, copied=copied, address=address,
                                 db_path=self.db_path)

    def summary(self) -> dict:
        return copy_summary(db_path=self.db_path)


# ---------------------------------------------------------------------------
# KOL / wallet consensus (Phase C4)
# ---------------------------------------------------------------------------


def consensus_signals(window_sec: float = 300.0, min_wallets: int = 2,
                     db_path=DEFAULT_DB, now: Optional[float] = None,
                     action: str = ACTION_BUY) -> list[dict]:
    """Compute consensus from persisted copy signals.

    Returns one entry per token that at least ``min_wallets`` distinct tracked
    wallets signalled within ``window_sec``. Computed only from persisted
    signals (no fabrication).
    """
    nnow = time.time() if now is None else float(now)
    cutoff = nnow - float(window_sec)
    try:
        con = connect(db_path)
        try:
            _ensure_copy_tables(con)
            signals = [dict(r) for r in con.execute(
                f"SELECT address, token, action, ts FROM {COPY_SIGNALS_TABLE} WHERE ts >= ?",
                (cutoff,)).fetchall()]
        finally:
            con.close()
    except Exception:
        return []
    by_token: dict[str, set[str]] = {}
    first_ts: dict[str, float] = {}
    last_ts: dict[str, float] = {}
    for sig in signals or []:
        ts = float(sig["ts"])
        if action and sig.get("action") != action:
            continue
        token = sig.get("token")
        if not token:
            continue
        addr = sig.get("address")
        if not addr:
            continue
        by_token.setdefault(str(token), set()).add(str(addr))
        first_ts[str(token)] = min(first_ts.get(str(token), ts), ts)
        last_ts[str(token)] = max(last_ts.get(str(token), ts), ts)
    out = []
    for token, wallets in by_token.items():
        if len(wallets) < int(min_wallets):
            continue
        out.append({
            "token": token,
            "wallets": sorted(wallets),
            "count": len(wallets),
            "window_sec": float(window_sec),
            "first_ts": first_ts.get(token),
            "last_ts": last_ts.get(token),
        })
    out.sort(key=lambda x: (-x["count"], -(x["last_ts"] or 0)))
    return out


kol_consensus = consensus_signals
wallet_consensus = consensus_signals


def get_copy_module_status(db_path=DEFAULT_DB) -> dict:
    """Read backend-owned module status. Unknown/missing = DEGRADED (fail-closed)."""
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        row = con.execute(
            f"SELECT status,detail,updated_at FROM {COPY_MODULE_STATE_TABLE} "
            f"WHERE state_key=?", ("module",)).fetchone()
    finally:
        con.close()
    if row is None:
        return {"status": "DEGRADED", "detail": "NO_EXPLICIT_STATUS",
                "updated_at": None}
    return {"status": str(row[0]), "detail": row[1], "updated_at": row[2]}


def set_copy_module_status(status: str, actor: str = "gui", reason: str = None,
                           db_path=DEFAULT_DB, now=None, reset_emergency=False) -> dict:
    """Backend-only controls. Never accepts a Live enable action."""
    allowed = ("ACTIVE", "PAUSED", "DEGRADED", "EMERGENCY")
    if status not in allowed:
        raise ValueError(f"unsupported module status: {status}")
    current = get_copy_module_status(db_path=db_path).get("status")
    if current == "EMERGENCY" and status != "EMERGENCY" and not (reset_emergency and status == "PAUSED"):
        # Emergency stop is cleared only by the explicit reset, which leads to
        # PAUSED. Pause/resume cannot silently bring copying back.
        raise ValueError("najpierw zdejmij stop awaryjny")
    now = time.time() if now is None else float(now)
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _begin_write(con)
        con.execute(
            f"""INSERT INTO {COPY_MODULE_STATE_TABLE}
                (state_key,address,checkpoint_ts,checkpoint_slot,checkpoint_signature,
                 status,detail,updated_at)
                VALUES ('module',NULL,NULL,NULL,NULL,?,?,?)
                ON CONFLICT(state_key) DO UPDATE SET
                  status=excluded.status, detail=excluded.detail,
                  updated_at=excluded.updated_at""",
            (status, None if reason is None else str(reason), now))
        _audit(con, action="COPY_MODULE_STATUS", address=None, scope="copy_controls",
               actor=str(actor), reason_codes=[status],
               detail={"status": status, "reason": reason}, ts=now)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return get_copy_module_status(db_path=db_path)


def prune_copy_history(older_than_sec: float, db_path=DEFAULT_DB, batch_size: int = 1000,
                       pause_sec: float = 0.0, now: Optional[float] = None) -> dict:
    """Usuwa stare zdarzenia, decyzje i audyt kopiowania; krótkie transakcje.

    Sygnały zostają: z całej ich historii uczy się meme_wallets.py.
    Decyzje tokenów z otwartą pozycją PAPER zostają: potrzebuje ich ponawianie sprzedaży.
    """
    from .copy_paper import PAPER_POSITIONS_TABLE, _ensure_paper_tables
    cutoff = (time.time() if now is None else float(now)) - float(older_than_sec)
    deleted = {}
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _ensure_paper_tables(con)
        con.commit()
        for table, key, column, extra in (
                (COPY_EVENTS_TABLE, "event_id", "observed_at", ""),
                (COPY_AUDIT_TABLE, "audit_id", "ts", ""),
                (COPY_DECISIONS_TABLE, "decision_id", "created_at",
                 f" AND NOT EXISTS (SELECT 1 FROM {PAPER_POSITIONS_TABLE} p WHERE p.qty_raw != '0' "
                 f"AND p.address={COPY_DECISIONS_TABLE}.address AND p.mint={COPY_DECISIONS_TABLE}.token)")):
            deleted[table] = 0
            while True:
                cur = con.execute(
                    f"DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table} "
                    f"WHERE {column} < ?{extra} LIMIT ?)", (cutoff, int(batch_size)))
                con.commit()
                deleted[table] += max(cur.rowcount, 0)
                if cur.rowcount < batch_size:
                    break
                if pause_sec:
                    time.sleep(pause_sec)
    finally:
        con.close()
    return deleted


def set_copy_wallet_status(address: str, status: str, actor: str = "gui",
                           db_path=DEFAULT_DB, now=None) -> dict:
    """Pause/resume a watched wallet. Public address only, never a private key."""
    if status not in ("ACTIVE", "PAUSED", "DISABLED"):
        raise ValueError(f"unsupported wallet status: {status}")
    if not isinstance(address, str) or not (16 <= len(address.strip()) <= 100):
        raise ValueError("invalid wallet address")
    now = time.time() if now is None else float(now)
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)
        _begin_write(con)
        enabled = 1 if status == "ACTIVE" else 0
        con.execute(
            f"UPDATE {COPY_WATCHLIST_TABLE} SET enabled=? WHERE address=?",
            (enabled, address.strip()))
        _audit(con, action="COPY_WALLET_STATUS", address=address.strip(),
               scope="copy_controls", actor=str(actor), reason_codes=[status],
               detail={"address": address.strip(), "status": status}, ts=now)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return {"address": address.strip(), "status": status}


def copy_observability_snapshot(db_path=DEFAULT_DB) -> dict:
    """Deterministic, offline metrics from persisted copy records."""
    con = connect(db_path)
    try:
        _ensure_copy_tables(con)

        def count(sql, params=()):
            row = con.execute(sql, params).fetchone()
            return int(row[0]) if row and row[0] is not None else 0

        decisions = {}
        for row in con.execute(
                f"SELECT decision,COUNT(*) FROM {COPY_DECISIONS_TABLE} "
                f"GROUP BY decision ORDER BY decision"):
            decisions[str(row[0])] = int(row[1])
        reasons = {}
        for row in con.execute(
                f"SELECT reason_codes,COUNT(*) FROM {COPY_DECISIONS_TABLE} "
                f"WHERE reason_codes IS NOT NULL GROUP BY reason_codes"):
            reasons[str(row[0])] = int(row[1])
        return {
            "observed_events": count(f"SELECT COUNT(*) FROM {COPY_EVENTS_TABLE}"),
            "signals": count(f"SELECT COUNT(*) FROM {COPY_SIGNALS_TABLE}"),
            "decisions": decisions,
            "decision_reasons": reasons,
            "source_events_lag_sec": None,  # measured at watcher level; not faked
            "quote_stale_rate": None,
            "provider_error_rate": None,
            "duplicates_blocked": reasons.get(REASON_DUPLICATE, 0),
        }
    finally:
        con.close()


__all__ = [
    "COPY_VERSION",
    "EVENT_VERSION",
    "COPY_WATCHLIST_TABLE",
    "COPY_SIGNALS_TABLE",
    "COPY_EVENTS_TABLE",
    "COPY_MODULE_STATE_TABLE",
    "COPY_AUDIT_TABLE",
    "COPY_DECISIONS_TABLE",
    "DECISION_VERSION",
    "LABEL_KOL",
    "LABEL_SMART_MONEY",
    "LABEL_WHALE",
    "ACTION_BUY",
    "ACTION_SELL",
    "ACTION_TRANSFER",
    "DEFAULT_COPY_ENABLED",
    "DEFAULT_COPY_MAX_POSITION_USD",
    "DEFAULT_COPY_SLIPPAGE_BPS",
    "DEFAULT_COPY_CONFIDENCE_MIN",
    "DEFAULT_MAX_EVENT_AGE_SEC",
    "DEFAULT_MAX_SNAPSHOT_GAP_SEC",
    "EVENT_BUY",
    "EVENT_SELL",
    "EVENT_REDUCE",
    "EVENT_CLOSE",
    "EVENT_TRANSFER",
    "EVENT_UNKNOWN",
    "REASON_BASELINE",
    "REASON_BALANCE_DELTA",
    "REASON_DATA_UNAVAILABLE",
    "REASON_DATA_DEGRADED",
    "REASON_FINALITY_UNKNOWN",
    "REASON_STALE_EVENT",
    "REASON_STALE_BASELINE",
    "REASON_SOURCE_GAP",
    "REASON_NO_BALANCE_DATA",
    "REASON_TRANSFER",
    "REASON_UNKNOWN_EVENT",
    "REASON_DUPLICATE",
    "REASON_CHECKPOINT_HELD",
    "REASON_UNSUPPORTED_EVENT",
    "REASON_NO_QUOTE",
    "REASON_QUOTE_STALE",
    "REASON_QUOTE_MISMATCH",
    "REASON_PRICE_IMPACT",
    "REASON_NO_RISK_AUTHORIZER",
    "REASON_RISK_REJECTED",
    "REASON_NO_POSITION",
    "REASON_NO_SIZING_DATA",
    "REASON_WALLET_PAUSED",
    "REASON_LIVE_DISABLED",
    "DECISION_COPY_BUY",
    "DECISION_COPY_SELL",
    "DECISION_COPY_PARTIAL_SELL",
    "DECISION_IGNORE",
    "DECISION_WAIT_FOR_DATA",
    "DECISION_REJECT_RISK",
    "DECISION_REJECT_STALE",
    "DECISION_REJECT_UNSUPPORTED_EVENT",
    "SIZING_FIXED_AMOUNT",
    "SIZING_SOURCE_RATIO",
    "SIZING_PORTFOLIO_PERCENT",
    "SIZING_RISK_BASED",
    "MODE_PAPER",
    "MODE_LIVE",
    "SOL_MINT",
    "LAMPORTS_PER_SOL",
    "make_event_id",
    "CopySignal",
    "CopyWatchlist",
    "detect_copy_signals",
    "record_copy_signal",
    "save_copy_signal",
    "get_copy_signal",
    "list_copy_signals",
    "list_copy_events",
    "get_copy_checkpoint",
    "record_copy_batch",
    "record_copy_decision",
    "list_copy_decisions",
    "plan_copy_size",
    "CopyDecision",
    "CopyDecisionEngine",
    "mark_copied",
    "copy_summary",
    "CopyTrader",
    "consensus_signals",
    "kol_consensus",
    "wallet_consensus",
    "get_copy_module_status",
    "set_copy_module_status",
    "set_copy_wallet_status",
    "prune_copy_history",
    "copy_observability_snapshot",
]
