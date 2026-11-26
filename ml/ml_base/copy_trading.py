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



import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB
from .wallet import WalletIntel, SOURCE_GMGM, SOURCE_RPC

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

COPY_VERSION = 1

COPY_WATCHLIST_TABLE = "copy_watchlist"
COPY_SIGNALS_TABLE = "copy_signals"

# Watchlist labels
LABEL_KOL = "kol"
LABEL_SMART_MONEY = "smart_money"
LABEL_WHALE = "whale"

# Copy actions
ACTION_BUY = "buy"
ACTION_SELL = "sell"
ACTION_TRANSFER = "transfer"

# Defaults
DEFAULT_COPY_ENABLED = False          # auto-copy off by default (paper advisory)
DEFAULT_COPY_MAX_POSITION_USD = 100.0
DEFAULT_COPY_SLIPPAGE_BPS = 50.0
DEFAULT_COPY_CONFIDENCE_MIN = "low"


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
        }
        for col, typ in additions.items():
            if col not in cols:
                con.execute(f"ALTER TABLE {COPY_SIGNALS_TABLE} ADD COLUMN {col} {typ}")
                con.commit()
        # index for dedup
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_copy_signals_dedup ON {COPY_SIGNALS_TABLE}(dedup_key)")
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
        return [r["address"] for r in self.get_entries(enabled_only=enabled_only)]


# ---------------------------------------------------------------------------
# Signal detection from wallet snapshots
# ---------------------------------------------------------------------------


def detect_copy_signals(current: WalletIntel | dict,
                        previous: Optional[WalletIntel | dict] = None,
                        watchlist: Optional[CopyWatchlist] = None,
                        baseline_ts: Optional[float] = None,
                        max_baseline_age_sec: Optional[float] = 300.0,
                        max_age_sec: Optional[float] = None,
                        max_age: Optional[float] = None,
                        now: Optional[float] = None,
                        db_path=DEFAULT_DB,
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

    # A missing holdings list means the provider did not return usable data.
    # Never infer buys/sells/transfers from an unavailable snapshot.
    if not isinstance(cur.get("holdings"), list) or not isinstance(prev.get("holdings"), list):
        return []

    cur_holdings = cur.get("holdings") or []
    prev_holdings = prev.get("holdings") or []
    cur_mints = {h.get("mint") for h in cur_holdings if isinstance(h, dict)}
    prev_mints = {h.get("mint") for h in prev_holdings if isinstance(h, dict)}

    # New holdings -> potential buys.
    for h in cur_holdings:
        if not isinstance(h, dict):
            continue
        mint = h.get("mint")
        if not mint or mint in prev_mints:
            continue
        amount = _ui_amount(h)
        signals.append(CopySignal(
            address=address, token=str(mint), action=ACTION_BUY,
            amount_usd=None, token_amount=amount, source_tx=None,
            confidence="low",
            label=(cur.get("labels") or [None])[0] if cur.get("labels") else None,
            raw={k: cur.get(k) for k in ("balance_native", "balance_usd")},
        ))

    # Disappeared holdings -> potential sells.
    for h in prev_holdings:
        if not isinstance(h, dict):
            continue
        mint = h.get("mint")
        if not mint or mint in cur_mints:
            continue
        amount = _ui_amount(h)
        signals.append(CopySignal(
            address=address, token=str(mint), action=ACTION_SELL,
            amount_usd=None, token_amount=amount, source_tx=None,
            confidence="low",
            label=(cur.get("labels") or [None])[0] if cur.get("labels") else None,
            raw={k: cur.get(k) for k in ("balance_native", "balance_usd")},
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
            signals.append(CopySignal(
                address=address, token=None, action=ACTION_TRANSFER,
                amount_usd=None, source_tx=None, confidence="low",
                label=(cur.get("labels") or [None])[0] if cur.get("labels") else None,
                tx_delta=cur_tx - prev_tx,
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


def record_copy_signal(signal: CopySignal | dict,
                       db_path=DEFAULT_DB) -> str:
    """Persist a copy signal.  Additive only: never deletes/modifies."""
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
        # De-duplicate by dedup_key (Phase C1).
        try:
            existing = con.execute(
                f"SELECT signal_id FROM {COPY_SIGNALS_TABLE} WHERE dedup_key=?",
                (dedup_key,),
            ).fetchone()
            if existing is not None:
                return str(existing[0] if not isinstance(existing, dict) else existing.get("signal_id"))
        except Exception:
            pass
        con.execute(
            f"""INSERT INTO {COPY_SIGNALS_TABLE}
               (signal_id, address, token, action, amount_usd, token_amount,
                source_tx, slot, observed_price, confidence, label, ts, copied,
                copy_result, decision, reason, paper_trade_id, baseline_status,
                dedup_key, raw_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                sid,
                str(address),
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
            ),
        )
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


def _to_float(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out != float("inf") and out != float("-inf") else None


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
                    record_copy_signal(sig, db_path=self.db_path)
                except Exception:  # pragma: no cover - persistence must not break
                    pass
                if self.auto_copy and self._should_copy(sig):
                    try:
                        mark_copied(sig["signal_id"], result="paper_advisory",
                                    db_path=self.db_path)
                    except Exception:  # pragma: no cover - defensive
                        pass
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
    try:
        signals = list_copy_signals(limit=100000, db_path=db_path)
    except Exception:
        return []
    nnow = time.time() if now is None else float(now)
    cutoff = nnow - float(window_sec)
    by_token: dict[str, set[str]] = {}
    first_ts: dict[str, float] = {}
    last_ts: dict[str, float] = {}
    for sig in signals or []:
        try:
            ts = float(sig.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < cutoff:
            continue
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


__all__ = [
    "COPY_VERSION",
    "COPY_WATCHLIST_TABLE",
    "COPY_SIGNALS_TABLE",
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
    "CopySignal",
    "CopyWatchlist",
    "detect_copy_signals",
    "record_copy_signal",
    "save_copy_signal",
    "get_copy_signal",
    "list_copy_signals",
    "mark_copied",
    "copy_summary",
    "CopyTrader",
    "consensus_signals",
    "kol_consensus",
    "wallet_consensus",
]
