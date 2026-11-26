"""Fee Analysis — effective trading-cost intelligence (Stage 13).

Turns Stage 9 on-chain fee fields (buy / sell / transfer fee in basis points)
into one honest number: the estimated round-trip cost of a paper trade.  Adds
slippage, classifies the cost, and records an advisory result.

Never executes trades, signs transactions, or changes risk limits.  LIVE_MODE
stays off; every result is advisory and ``can_place_trade`` is always False.
Fail-closed: unknown fee data yields ``unknown`` risk, never a fake zero.

Persistence (additive): ``fee_analyses`` table in the ML SQLite database.
All logic testable offline with fixtures.
"""

# Spis treści (główne elementy):
# - FeeAnalysis
# - _risk_from_bps
# - analyze_fees
# - is_fee_acceptable
# - fetch_fee_analysis
# - safe_fee_analysis
# - _ensure_fee_table
# - record_fee_analysis
# - get_fee_analysis
# - latest_fee_analysis
# - fee_summary
# - _decode_row



import json
import time
import uuid
from typing import Optional

from .store import connect, DEFAULT_DB
from .onchain import (
    OnchainIntel,
    OnchainClient,
    OnchainSource,
    fetch_onchain_intel,
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_LOW,
    CONFIDENCE_UNKNOWN,
    _to_float,
    _first,
)

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

FEE_VERSION = 1

FEE_TABLE = "fee_analyses"

# Risk levels
FEE_RISK_LOW = "low"
FEE_RISK_MEDIUM = "medium"
FEE_RISK_HIGH = "high"
FEE_RISK_EXTREME = "extreme"
FEE_RISK_UNKNOWN = "unknown"

# Total round-trip cost thresholds (basis points, fees + slippage).
DEFAULT_SLIPPAGE_BPS = 50.0
FEE_MEDIUM_BPS = 100.0
FEE_HIGH_BPS = 300.0
FEE_EXTREME_BPS = 1000.0

# Default advisory gate for paper entries.
DEFAULT_MAX_ROUND_TRIP_BPS = 300.0

# Individual fee warning thresholds (basis points).
SINGLE_FEE_WARN_BPS = 100.0
TRANSFER_FEE_WARN_BPS = 50.0


# ---------------------------------------------------------------------------
# Analysis container
# ---------------------------------------------------------------------------


class FeeAnalysis(dict):
    """Estimated fee / cost profile for one mint."""

    def __init__(self, mint: str, **fields):
        super().__init__()
        self["mint"] = str(mint)
        self["buy_fee_bps"] = _to_float(fields.pop("buy_fee_bps", None))
        self["sell_fee_bps"] = _to_float(fields.pop("sell_fee_bps", None))
        self["transfer_fee_bps"] = _to_float(fields.pop("transfer_fee_bps", None))
        self["slippage_bps"] = _to_float(
            fields.pop("slippage_bps", DEFAULT_SLIPPAGE_BPS))
        self["round_trip_fee_bps"] = _to_float(
            fields.pop("round_trip_fee_bps", None))
        self["total_cost_bps"] = _to_float(fields.pop("total_cost_bps", None))
        self["total_cost_pct"] = _to_float(fields.pop("total_cost_pct", None))
        self["risk"] = fields.pop("risk", FEE_RISK_UNKNOWN)
        self["flags"] = list(fields.pop("flags", []) or [])
        self["confidence"] = fields.pop("confidence", CONFIDENCE_UNKNOWN)
        self["sources"] = list(fields.pop("sources", []) or [])
        self["provider"] = fields.pop("provider", None)
        self["ts"] = float(fields.pop("ts", time.time()))
        self["advisory"] = True
        self["can_place_trade"] = False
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
        return (f"FeeAnalysis(mint={self.get('mint')!r}, "
                f"cost_bps={self.get('total_cost_bps')!r}, "
                f"risk={self.get('risk')!r})")


# ---------------------------------------------------------------------------
# Pure analysis
# ---------------------------------------------------------------------------


def _risk_from_bps(total_bps: Optional[float]) -> str:
    if total_bps is None:
        return FEE_RISK_UNKNOWN
    if total_bps >= FEE_EXTREME_BPS:
        return FEE_RISK_EXTREME
    if total_bps >= FEE_HIGH_BPS:
        return FEE_RISK_HIGH
    if total_bps >= FEE_MEDIUM_BPS:
        return FEE_RISK_MEDIUM
    return FEE_RISK_LOW


def analyze_fees(intel: OnchainIntel | dict,
                 slippage_bps: float = DEFAULT_SLIPPAGE_BPS) -> FeeAnalysis:
    """Build a :class:`FeeAnalysis` from an on-chain intel snapshot.

    Round-trip fee = buy fee + sell fee + 2 x transfer fee (a transfer fee is
    charged on both the entry and the exit transfer).  Slippage is added once
    as a cost estimate. Missing fee fields stay ``None``; if any fee component
    is missing, the result is ``unknown`` rather than a misleading zero.
    """
    try:
        data = intel.to_dict() if isinstance(intel, OnchainIntel) else dict(intel or {})
    except Exception:  # pragma: no cover - defensive
        data = {}
    mint = str(data.get("mint") or "")
    buy = _to_float(_first(data.get("buy_fee_bps"), data.get("buy_tax_bps")))
    sell = _to_float(_first(data.get("sell_fee_bps"), data.get("sell_tax_bps")))
    transfer = _to_float(_first(data.get("transfer_fee_bps"),
                                data.get("transfer_tax_bps")))
    buy = buy if buy is not None and buy >= 0 else None
    sell = sell if sell is not None and sell >= 0 else None
    transfer = transfer if transfer is not None and transfer >= 0 else None
    try:
        slip = float(slippage_bps)
    except (TypeError, ValueError):
        slip = DEFAULT_SLIPPAGE_BPS
    if slip < 0:
        slip = 0.0

    flags: list[str] = []
    round_trip_fee = None
    if buy is not None and sell is not None and transfer is not None:
        round_trip_fee = buy + sell + 2.0 * transfer
        if transfer > 0:
            flags.append("transfer_fee")
        if buy >= SINGLE_FEE_WARN_BPS:
            flags.append("high_buy_fee")
        if sell >= SINGLE_FEE_WARN_BPS:
            flags.append("high_sell_fee")
        if transfer >= TRANSFER_FEE_WARN_BPS:
            flags.append("high_transfer_fee")
    else:
        flags.append("unknown_fees")

    total = None if round_trip_fee is None else round_trip_fee + slip
    risk = _risk_from_bps(total)
    if total is not None and total >= FEE_HIGH_BPS:
        flags.append("high_total_cost")

    confidence = str(data.get("confidence") or CONFIDENCE_UNKNOWN)
    if round_trip_fee is None:
        confidence = CONFIDENCE_UNKNOWN

    return FeeAnalysis(
        mint,
        buy_fee_bps=buy,
        sell_fee_bps=sell,
        transfer_fee_bps=transfer,
        slippage_bps=slip,
        round_trip_fee_bps=round_trip_fee,
        total_cost_bps=total,
        total_cost_pct=None if total is None else total / 100.0,
        risk=risk,
        flags=flags,
        confidence=confidence,
        sources=list(data.get("sources") or []),
        provider=data.get("provider"),
        ts=float(data.get("timestamp") or time.time()),
    )


def is_fee_acceptable(analysis: FeeAnalysis | dict,
                      max_round_trip_bps: float = DEFAULT_MAX_ROUND_TRIP_BPS
                      ) -> bool:
    """Advisory paper gate.  Unknown cost is **not** acceptable (fail-closed)."""
    try:
        data = analysis.to_dict() if isinstance(analysis, FeeAnalysis) \
            else dict(analysis or {})
        total = _to_float(data.get("total_cost_bps"))
    except Exception:  # pragma: no cover - defensive
        return False
    if total is None:
        return False
    try:
        limit = float(max_round_trip_bps)
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_ROUND_TRIP_BPS
    return total <= limit


fees_ok_for_paper = is_fee_acceptable


# ---------------------------------------------------------------------------
# Fetch helpers
# ---------------------------------------------------------------------------


def fetch_fee_analysis(mint: str, pool: Optional[str] = None,
                       sources: Optional[list[OnchainSource]] = None,
                       client: Optional[OnchainClient] = None,
                       slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
                       ) -> FeeAnalysis:
    """Fetch on-chain intel and analyze its fee fields.  Never raises."""
    intel = fetch_onchain_intel(mint=mint, pool=pool, sources=sources,
                                client=client)
    return analyze_fees(intel, slippage_bps=slippage_bps)


def safe_fee_analysis(mint: str, pool: Optional[str] = None,
                      sources: Optional[list[OnchainSource]] = None,
                      client: Optional[OnchainClient] = None,
                      slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
                      ) -> FeeAnalysis:
    """Fail-closed wrapper around :func:`fetch_fee_analysis`."""
    try:
        return fetch_fee_analysis(mint=mint, pool=pool, sources=sources,
                                  client=client, slippage_bps=slippage_bps)
    except Exception:  # pragma: no cover - defensive
        return FeeAnalysis(mint or "")


fetch_fees = safe_fee_analysis


# ---------------------------------------------------------------------------
# Persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_fee_table(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {FEE_TABLE} (
        analysis_id TEXT PRIMARY KEY,
        mint TEXT NOT NULL,
        ts REAL NOT NULL,
        buy_fee_bps REAL,
        sell_fee_bps REAL,
        transfer_fee_bps REAL,
        slippage_bps REAL,
        round_trip_fee_bps REAL,
        total_cost_bps REAL,
        total_cost_pct REAL,
        risk TEXT NOT NULL DEFAULT 'unknown',
        flags_json TEXT,
        confidence TEXT NOT NULL DEFAULT 'unknown',
        sources_json TEXT,
        provider TEXT,
        raw_json TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_fee_mint ON {FEE_TABLE}(mint);
    CREATE INDEX IF NOT EXISTS idx_fee_ts ON {FEE_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_fee_risk ON {FEE_TABLE}(risk);
    """)


def record_fee_analysis(analysis: FeeAnalysis | dict,
                        db_path=DEFAULT_DB) -> str:
    """Persist a fee analysis.  Additive only: never deletes or modifies rows."""
    if isinstance(analysis, FeeAnalysis):
        data = analysis.to_dict()
    elif isinstance(analysis, dict):
        data = dict(analysis)
    else:
        raise ValueError("analysis must be FeeAnalysis or dict")
    mint = data.get("mint")
    if not mint:
        raise ValueError("mint is required")
    analysis_id = str(data.get("analysis_id") or uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_fee_table(con)
        con.execute(
            f"""INSERT OR IGNORE INTO {FEE_TABLE}
               (analysis_id, mint, ts, buy_fee_bps, sell_fee_bps,
                transfer_fee_bps, slippage_bps, round_trip_fee_bps,
                total_cost_bps, total_cost_pct, risk, flags_json, confidence,
                sources_json, provider, raw_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                analysis_id,
                str(mint),
                float(data.get("ts") or time.time()),
                _to_float(data.get("buy_fee_bps")),
                _to_float(data.get("sell_fee_bps")),
                _to_float(data.get("transfer_fee_bps")),
                _to_float(data.get("slippage_bps")),
                _to_float(data.get("round_trip_fee_bps")),
                _to_float(data.get("total_cost_bps")),
                _to_float(data.get("total_cost_pct")),
                str(data.get("risk") or FEE_RISK_UNKNOWN),
                None if not data.get("flags") else json.dumps(list(data["flags"])),
                str(data.get("confidence") or CONFIDENCE_UNKNOWN),
                None if not data.get("sources") else json.dumps(list(data["sources"])),
                data.get("provider"),
                None if data.get("raw") is None else json.dumps(
                    data["raw"], default=str),
                time.time(),
            ),
        )
        con.commit()
    finally:
        con.close()
    return analysis_id


save_fee_analysis = record_fee_analysis


def get_fee_analysis(analysis_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_fee_table(con)
        row = con.execute(
            f"SELECT * FROM {FEE_TABLE} WHERE analysis_id=?", (analysis_id,)
        ).fetchone()
        return _decode_row(dict(row)) if row else None
    finally:
        con.close()


def latest_fee_analysis(mint: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_fee_table(con)
        row = con.execute(
            f"SELECT * FROM {FEE_TABLE} WHERE mint=? ORDER BY ts DESC LIMIT 1",
            (str(mint),),
        ).fetchone()
        return _decode_row(dict(row)) if row else None
    finally:
        con.close()


def fee_summary(db_path=DEFAULT_DB, period: Optional[float] = None) -> dict:
    con = connect(db_path)
    try:
        _ensure_fee_table(con)
        where, params = "", ()
        if period is not None:
            where = " WHERE ts > ?"
            params = (time.time() - float(period),)
        total = con.execute(
            f"SELECT COUNT(*) FROM {FEE_TABLE}{where}", params
        ).fetchone()[0]
        by_risk = {r[0]: r[1] for r in con.execute(
            f"SELECT risk, COUNT(*) FROM {FEE_TABLE}{where} GROUP BY risk",
            params,
        ).fetchall()}
        avg = con.execute(
            f"SELECT AVG(total_cost_bps) FROM {FEE_TABLE}{where}", params
        ).fetchone()[0]
        latest = con.execute(
            f"SELECT * FROM {FEE_TABLE}{where} ORDER BY ts DESC LIMIT 1", params
        ).fetchone()
        return {
            "total": total,
            "by_risk": by_risk,
            "avg_total_cost_bps": None if avg is None else round(float(avg), 2),
            "high_risk_count": by_risk.get(FEE_RISK_HIGH, 0)
            + by_risk.get(FEE_RISK_EXTREME, 0),
            "latest": _decode_row(dict(latest)) if latest else None,
        }
    finally:
        con.close()


def _decode_row(row: dict) -> dict:
    for key in ("flags_json", "sources_json", "raw_json"):
        value = row.pop(key, None)
        if value:
            try:
                row[key.replace("_json", "")] = json.loads(value)
            except (TypeError, ValueError):
                row[key.replace("_json", "")] = value
        elif key == "flags_json":
            row["flags"] = []
        elif key == "sources_json":
            row["sources"] = []
    return row


# ---------------------------------------------------------------------------
# OOP wrapper
# ---------------------------------------------------------------------------


class FeeAnalyzer:
    """Fetch, analyze, persist and read fee profiles."""

    def __init__(self, sources: Optional[list[OnchainSource]] = None,
                 client: Optional[OnchainClient] = None,
                 db_path=DEFAULT_DB,
                 slippage_bps: float = DEFAULT_SLIPPAGE_BPS):
        self.sources = sources
        self.client = client
        self.db_path = db_path
        self.slippage_bps = slippage_bps

    def analyze(self, intel: OnchainIntel | dict) -> FeeAnalysis:
        return analyze_fees(intel, slippage_bps=self.slippage_bps)

    def fetch(self, mint: str, pool: Optional[str] = None) -> FeeAnalysis:
        return fetch_fee_analysis(mint=mint, pool=pool, sources=self.sources,
                                  client=self.client,
                                  slippage_bps=self.slippage_bps)

    def safe_fetch(self, mint: str, pool: Optional[str] = None) -> FeeAnalysis:
        return safe_fee_analysis(mint=mint, pool=pool, sources=self.sources,
                                 client=self.client,
                                 slippage_bps=self.slippage_bps)

    def record(self, analysis: FeeAnalysis | dict) -> str:
        return record_fee_analysis(analysis, db_path=self.db_path)

    def latest(self, mint: str) -> Optional[dict]:
        return latest_fee_analysis(mint, db_path=self.db_path)

    def summary(self, period: Optional[float] = None) -> dict:
        return fee_summary(db_path=self.db_path, period=period)


def fee_for_decision(mint: str, pool: Optional[str] = None,
                     slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
                     db_path=DEFAULT_DB) -> dict:
    """Advisory fee snapshot for a decision.  Never authorizes a trade."""
    analysis = safe_fee_analysis(mint=mint, pool=pool, slippage_bps=slippage_bps)
    try:
        record_fee_analysis(analysis, db_path=db_path)
    except Exception:  # pragma: no cover - persistence is best-effort
        pass
    result = analysis.to_dict()
    result["acceptable"] = is_fee_acceptable(analysis)
    return result


__all__ = [
    "FEE_VERSION", "FEE_TABLE",
    "FEE_RISK_LOW", "FEE_RISK_MEDIUM", "FEE_RISK_HIGH",
    "FEE_RISK_EXTREME", "FEE_RISK_UNKNOWN",
    "DEFAULT_SLIPPAGE_BPS", "DEFAULT_MAX_ROUND_TRIP_BPS",
    "FeeAnalysis", "FeeAnalyzer",
    "analyze_fees", "is_fee_acceptable", "fees_ok_for_paper",
    "fetch_fee_analysis", "safe_fee_analysis", "fetch_fees",
    "record_fee_analysis", "save_fee_analysis", "get_fee_analysis",
    "latest_fee_analysis", "fee_summary", "fee_for_decision",
]
