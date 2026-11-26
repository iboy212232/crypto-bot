"""KOL Tracking — KOL / smart-money consensus signals (Stage 12).

Read-only, advisory layer that turns wallet activity from Stage 10/11 into
per-token KOL consensus.  It answers one question: *are several known KOL or
smart-money wallets buying or selling this mint right now?*

Never executes trades, signs transactions, or changes risk limits.  LIVE_MODE
stays off; consensus output is advisory only.  Fail-closed: missing or bad
provider data yields no signals, never an exception.

Persistence (additive): ``kol_signals`` table in the ML SQLite database.
All logic testable offline with fixtures.
"""

# Spis treści (główne elementy):
# - KOLSignal
# - _watch_labels
# - detect_kol_signals
# - _consensus_level
# - kol_consensus
# - _ensure_kol_table
# - record_kol_signal
# - get_kol_signal
# - list_kol_signals
# - kol_summary
# - KOLTracker
# - _to_float



import json
import sqlite3
import time
import uuid
from typing import Any, Optional

from .store import connect, DEFAULT_DB
from .copy_trading import (
    LABEL_KOL,
    LABEL_SMART_MONEY,
    ACTION_BUY,
    ACTION_SELL,
    ACTION_TRANSFER,
    CopyWatchlist,
    detect_copy_signals,
)
from .wallet import WalletIntel

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

KOL_VERSION = 1

KOL_TABLE = "kol_signals"

KOL_LABELS = (LABEL_KOL, LABEL_SMART_MONEY)

# Consensus thresholds (distinct wallets, one direction).
DEFAULT_CONSENSUS_WINDOW_SEC = 3600.0
CONSENSUS_MEDIUM_WALLETS = 2
CONSENSUS_HIGH_WALLETS = 3

# Consensus levels
CONSENSUS_NONE = "none"
CONSENSUS_LOW = "low"
CONSENSUS_MEDIUM = "medium"
CONSENSUS_HIGH = "high"

# Defaults
DEFAULT_KOL_MIN_CONFIDENCE = CONSENSUS_LOW


# ---------------------------------------------------------------------------
# Signal container
# ---------------------------------------------------------------------------


class KOLSignal(dict):
    """A single KOL / smart-money activity observation."""

    def __init__(self, wallet: str, mint: Optional[str], action: str,
                 label: str = LABEL_KOL, amount_usd: Optional[float] = None,
                 confidence: str = "low", source: Optional[str] = None,
                 **fields):
        super().__init__()
        self["signal_id"] = fields.pop("signal_id", str(uuid.uuid4()))
        self["wallet"] = str(wallet)
        self["mint"] = str(mint) if mint is not None else None
        self["action"] = action
        self["label"] = label
        self["amount_usd"] = amount_usd
        self["confidence"] = confidence
        self["source"] = source
        self["ts"] = float(fields.pop("ts", time.time()))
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

    def __repr__(self):
        return (f"KOLSignal(wallet={self.get('wallet')!r}, "
                f"mint={self.get('mint')!r}, action={self.get('action')!r})")


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _watch_labels(watchlist: Optional[CopyWatchlist]) -> dict[str, str]:
    """Return ``{address: label}`` for KOL / smart-money watchlist entries."""
    if watchlist is None:
        return {}
    try:
        rows = watchlist.get_entries(enabled_only=True)
    except Exception:  # pragma: no cover - fail-closed
        return {}
    labels = {}
    for row in rows:
        label = str(row.get("label") or "")
        if label in KOL_LABELS:
            labels[str(row.get("address"))] = label
    return labels


def detect_kol_signals(current: WalletIntel | dict,
                       previous: Optional[WalletIntel | dict] = None,
                       watchlist: Optional[CopyWatchlist] = None
                       ) -> list[KOLSignal]:
    """Detect KOL activity from two wallet snapshots.

    Reuses Stage 11 change detection (new holding = buy, disappeared holding =
    sell, transaction increase = transfer) and keeps only KOL / smart-money
    wallets.  Without a watchlist, the wallet's own labels decide.

    Fail-closed: returns ``[]`` on any bad input.
    """
    try:
        raw = detect_copy_signals(current, previous, watchlist=watchlist)
    except Exception:  # pragma: no cover - defensive
        return []

    labels = _watch_labels(watchlist)
    intel_labels = []
    try:
        data = current.to_dict() if isinstance(current, WalletIntel) else dict(current or {})
        intel_labels = [str(x) for x in (data.get("labels") or [])]
    except Exception:  # pragma: no cover - defensive
        intel_labels = []

    out: list[KOLSignal] = []
    for sig in raw:
        wallet = str(sig.get("address") or "")
        if not wallet:
            continue
        label = labels.get(wallet)
        if label is None:
            label = next((x for x in intel_labels if x in KOL_LABELS), None)
        if label is None:
            continue
        out.append(KOLSignal(
            wallet=wallet,
            mint=sig.get("token"),
            action=str(sig.get("action")),
            label=label,
            amount_usd=sig.get("amount_usd"),
            confidence=str(sig.get("confidence") or "low"),
            source="wallet_snapshot",
            tx_delta=sig.get("tx_delta"),
            raw=sig.get("raw"),
        ))
    return out


# ---------------------------------------------------------------------------
# Consensus
# ---------------------------------------------------------------------------


def _consensus_level(distinct_wallets: int, net: int) -> str:
    if distinct_wallets <= 0 or net == 0:
        return CONSENSUS_NONE
    if distinct_wallets >= CONSENSUS_HIGH_WALLETS:
        return CONSENSUS_HIGH
    if distinct_wallets >= CONSENSUS_MEDIUM_WALLETS:
        return CONSENSUS_MEDIUM
    return CONSENSUS_LOW


def kol_consensus(signals: list[KOLSignal | dict],
                  window_sec: float = DEFAULT_CONSENSUS_WINDOW_SEC,
                  now: Optional[float] = None) -> dict[str, dict]:
    """Aggregate KOL signals per mint into a consensus map.

    Returns ``{mint: {...}}`` with distinct wallet counts, buy/sell counts,
    net direction, consensus level and a 0..1 strength score.  Transfers are
    ignored for direction.  Signals older than *window_sec* are dropped.

    Fail-closed: bad rows are skipped, never raised.
    """
    cutoff = (now if now is not None else time.time()) - float(window_sec)
    grouped: dict[str, dict] = {}
    for raw in signals or []:
        try:
            sig = raw.to_dict() if isinstance(raw, KOLSignal) else dict(raw)
        except Exception:  # pragma: no cover - defensive
            continue
        mint = sig.get("mint")
        action = sig.get("action")
        if not mint or action not in (ACTION_BUY, ACTION_SELL):
            continue
        try:
            ts = float(sig.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts < cutoff:
            continue
        entry = grouped.setdefault(str(mint), {
            "mint": str(mint),
            "wallets": {},
            "buy_count": 0,
            "sell_count": 0,
            "buy_amount_usd": 0.0,
            "sell_amount_usd": 0.0,
            "signals": 0,
        })
        wallet = str(sig.get("wallet") or "")
        if wallet:
            entry["wallets"].setdefault(wallet, set()).add(action)
        if action == ACTION_BUY:
            entry["buy_count"] += 1
            try:
                entry["buy_amount_usd"] += float(sig.get("amount_usd") or 0.0)
            except (TypeError, ValueError):
                pass
        else:
            entry["sell_count"] += 1
            try:
                entry["sell_amount_usd"] += float(sig.get("amount_usd") or 0.0)
            except (TypeError, ValueError):
                pass
        entry["signals"] += 1

    out: dict[str, dict] = {}
    for mint, entry in grouped.items():
        buyers = {w for w, acts in entry["wallets"].items() if ACTION_BUY in acts}
        sellers = {w for w, acts in entry["wallets"].items() if ACTION_SELL in acts}
        distinct = len(buyers | sellers)
        net = len(buyers) - len(sellers)
        level = _consensus_level(distinct, net)
        strength = 0.0
        if distinct:
            strength = min(1.0, abs(net) / distinct * min(1.0, distinct / CONSENSUS_HIGH_WALLETS))
        out[mint] = {
            "mint": mint,
            "buy_wallets": len(buyers),
            "sell_wallets": len(sellers),
            "distinct_wallets": distinct,
            "buy_count": entry["buy_count"],
            "sell_count": entry["sell_count"],
            "buy_amount_usd": round(entry["buy_amount_usd"], 2),
            "sell_amount_usd": round(entry["sell_amount_usd"], 2),
            "net_wallets": net,
            "direction": "buy" if net > 0 else "sell" if net < 0 else "flat",
            "consensus": level,
            "strength": round(strength, 3),
            "signals": entry["signals"],
        }
    return out


# ---------------------------------------------------------------------------
# Persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_kol_table(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {KOL_TABLE} (
        signal_id TEXT PRIMARY KEY,
        wallet TEXT NOT NULL,
        mint TEXT,
        action TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '{LABEL_KOL}',
        amount_usd REAL,
        confidence TEXT NOT NULL DEFAULT 'low',
        source TEXT,
        ts REAL NOT NULL DEFAULT (unixepoch()),
        raw_json TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_kol_wallet ON {KOL_TABLE}(wallet);
    CREATE INDEX IF NOT EXISTS idx_kol_mint ON {KOL_TABLE}(mint);
    CREATE INDEX IF NOT EXISTS idx_kol_ts ON {KOL_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_kol_action ON {KOL_TABLE}(action);
    """)


def record_kol_signal(signal: KOLSignal | dict, db_path=DEFAULT_DB) -> str:
    """Persist a KOL signal.  Additive only: never deletes or modifies rows."""
    if isinstance(signal, KOLSignal):
        data = signal.to_dict()
    elif isinstance(signal, dict):
        data = dict(signal)
    else:
        raise ValueError("signal must be KOLSignal or dict")
    wallet = data.get("wallet")
    if not wallet:
        raise ValueError("wallet is required")
    signal_id = str(data.get("signal_id") or uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_kol_table(con)
        con.execute(
            f"""INSERT OR IGNORE INTO {KOL_TABLE}
               (signal_id, wallet, mint, action, label, amount_usd, confidence,
                source, ts, raw_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                signal_id,
                str(wallet),
                data.get("mint"),
                str(data.get("action") or ""),
                str(data.get("label") or LABEL_KOL),
                _to_float(data.get("amount_usd")),
                str(data.get("confidence") or "low"),
                data.get("source"),
                float(data.get("ts") or time.time()),
                None if data.get("raw") is None else json.dumps(
                    data["raw"], default=str),
            ),
        )
        con.commit()
    finally:
        con.close()
    return signal_id


save_kol_signal = record_kol_signal


def get_kol_signal(signal_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_kol_table(con)
        row = con.execute(
            f"SELECT * FROM {KOL_TABLE} WHERE signal_id=?", (signal_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def list_kol_signals(limit: int = 100, mint: Optional[str] = None,
                     db_path=DEFAULT_DB) -> list[dict]:
    con = connect(db_path)
    try:
        _ensure_kol_table(con)
        if mint:
            rows = con.execute(
                f"SELECT * FROM {KOL_TABLE} WHERE mint=? ORDER BY ts DESC LIMIT ?",
                (str(mint), int(limit)),
            ).fetchall()
        else:
            rows = con.execute(
                f"SELECT * FROM {KOL_TABLE} ORDER BY ts DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def kol_summary(db_path=DEFAULT_DB, period: Optional[float] = None) -> dict:
    """Aggregate stored KOL signals (counts, labels, top mints)."""
    con = connect(db_path)
    try:
        _ensure_kol_table(con)
        where, params = "", ()
        if period is not None:
            where = " WHERE ts > ?"
            params = (time.time() - float(period),)
        total = con.execute(
            f"SELECT COUNT(*) FROM {KOL_TABLE}{where}", params
        ).fetchone()[0]
        by_label = {r[0]: r[1] for r in con.execute(
            f"SELECT label, COUNT(*) FROM {KOL_TABLE}{where} GROUP BY label",
            params,
        ).fetchall()}
        by_action = {r[0]: r[1] for r in con.execute(
            f"SELECT action, COUNT(*) FROM {KOL_TABLE}{where} GROUP BY action",
            params,
        ).fetchall()}
        mint_where = " AND " if where else " WHERE "
        top_mints = [dict(r) for r in con.execute(
            f"SELECT mint, COUNT(*) AS signals, COUNT(DISTINCT wallet) AS wallets "
            f"FROM {KOL_TABLE}{where}{mint_where}mint IS NOT NULL "
            f"GROUP BY mint ORDER BY signals DESC LIMIT 10",
            params,
        ).fetchall()]
        return {
            "total": total,
            "by_label": by_label,
            "by_action": by_action,
            "top_mints": top_mints,
        }
    finally:
        con.close()


# ---------------------------------------------------------------------------
# OOP wrapper
# ---------------------------------------------------------------------------


class KOLTracker:
    """Stateful helper: watch KOL wallets, detect activity, read consensus."""

    def __init__(self, watchlist: Optional[CopyWatchlist] = None,
                 db_path=DEFAULT_DB):
        self.db_path = db_path
        self.watchlist = watchlist or CopyWatchlist(db_path=db_path)

    def watch(self, address: str, label: str = LABEL_KOL,
              note: Optional[str] = None) -> str:
        return self.watchlist.add(address, label=label, note=note)

    def unwatch(self, address: str) -> bool:
        return self.watchlist.remove(address)

    def list_watched(self, enabled_only: bool = True) -> list[dict]:
        return [r for r in self.watchlist.get_entries(enabled_only=enabled_only)
                if r.get("label") in KOL_LABELS]

    def check_wallet(self, current: WalletIntel | dict,
                     previous: Optional[WalletIntel | dict] = None,
                     persist: bool = True) -> list[KOLSignal]:
        """Detect and optionally persist KOL signals for one wallet."""
        signals = detect_kol_signals(current, previous, watchlist=self.watchlist)
        if persist:
            for sig in signals:
                try:
                    record_kol_signal(sig, db_path=self.db_path)
                except Exception:  # pragma: no cover - fail-closed
                    pass
        return signals

    def consensus(self, signals: Optional[list] = None,
                  window_sec: float = DEFAULT_CONSENSUS_WINDOW_SEC) -> dict:
        if signals is None:
            signals = list_kol_signals(limit=1000, db_path=self.db_path)
        return kol_consensus(signals, window_sec=window_sec)

    def top_tokens(self, limit: int = 10,
                   window_sec: float = DEFAULT_CONSENSUS_WINDOW_SEC) -> list[dict]:
        rows = list(self.consensus(window_sec=window_sec).values())
        rows.sort(key=lambda r: (r["consensus"] == CONSENSUS_HIGH,
                                 r["strength"], r["distinct_wallets"]),
                  reverse=True)
        return rows[:int(limit)]

    def summary(self, period: Optional[float] = None) -> dict:
        return kol_summary(db_path=self.db_path, period=period)


# ---------------------------------------------------------------------------
# Helpers / aliases
# ---------------------------------------------------------------------------


def _to_float(value) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def kol_for_decision(mint: str, window_sec: float = DEFAULT_CONSENSUS_WINDOW_SEC,
                     db_path=DEFAULT_DB) -> dict:
    """Advisory consensus snapshot for a mint.  Never authorizes a trade."""
    signals = list_kol_signals(limit=1000, mint=mint, db_path=db_path)
    consensus = kol_consensus(signals, window_sec=window_sec).get(
        str(mint), {
            "mint": str(mint), "buy_wallets": 0, "sell_wallets": 0,
            "distinct_wallets": 0, "buy_count": 0, "sell_count": 0,
            "buy_amount_usd": 0.0, "sell_amount_usd": 0.0, "net_wallets": 0,
            "direction": "flat", "consensus": CONSENSUS_NONE, "strength": 0.0,
            "signals": 0,
        })
    return {**consensus, "advisory": True, "can_place_trade": False}


__all__ = [
    "KOL_VERSION", "KOL_TABLE", "KOL_LABELS",
    "CONSENSUS_NONE", "CONSENSUS_LOW", "CONSENSUS_MEDIUM", "CONSENSUS_HIGH",
    "DEFAULT_CONSENSUS_WINDOW_SEC",
    "KOLSignal", "KOLTracker",
    "detect_kol_signals", "kol_consensus",
    "record_kol_signal", "save_kol_signal", "get_kol_signal",
    "list_kol_signals", "kol_summary", "kol_for_decision",
]
