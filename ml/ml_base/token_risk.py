"""Token Risk & Marketcap Depth — composite on-chain risk scoring (Stage 14).

Turns Stage 9 on-chain fields into one explainable risk profile: marketcap /
FDV dilution, liquidity depth, holder concentration, bundle rate, rug ratio and
volume.  Every flag carries its own weight, so the score can be audited.

Never executes trades, signs transactions, or changes risk limits.  LIVE_MODE
stays off; the score is advisory and ``can_place_trade`` is always False.
Fail-closed: missing data yields ``unknown`` risk, never a false ``low``.

Persistence (additive): ``token_risk_scores`` table in the ML SQLite database.
All logic testable offline with fixtures.
"""

# Spis treści (główne elementy):
# - TokenRisk
# - _risk_level
# - analyze_token_risk
# - is_risk_acceptable
# - fetch_token_risk
# - safe_token_risk
# - _ensure_risk_table
# - record_token_risk
# - get_token_risk
# - latest_token_risk
# - risk_summary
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
    _to_int,
    _first,
)

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

RISK_VERSION = 1

RISK_TABLE = "token_risk_scores"

# Risk levels
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
RISK_EXTREME = "extreme"
RISK_UNKNOWN = "unknown"

# Score thresholds (0..100).
RISK_MEDIUM_SCORE = 20.0
RISK_HIGH_SCORE = 40.0
RISK_EXTREME_SCORE = 65.0

# Default advisory gate for paper entries.
DEFAULT_MAX_RISK_SCORE = 40.0

# Flag weights.
WEIGHTS = {
    "extreme_fdv_dilution": 25,
    "high_fdv_dilution": 18,
    "fdv_dilution": 8,
    "very_thin_liquidity": 25,
    "thin_liquidity": 15,
    "low_liquidity": 5,
    "extreme_mcap_liq_ratio": 20,
    "high_mcap_liq_ratio": 10,
    "extreme_holder_concentration": 20,
    "high_holder_concentration": 10,
    "very_low_holder_count": 20,
    "low_holder_count": 10,
    "high_bundle_rate": 20,
    "bundle_activity": 10,
    "high_rug_ratio": 25,
    "rug_activity": 10,
    "low_volume_ratio": 10,
    "weak_volume_ratio": 5,
}


# ---------------------------------------------------------------------------
# Analysis container
# ---------------------------------------------------------------------------


class TokenRisk(dict):
    """Composite on-chain risk profile for one mint."""

    def __init__(self, mint: str, **fields):
        super().__init__()
        self["mint"] = str(mint)
        self["marketcap_usd"] = _to_float(fields.pop("marketcap_usd", None))
        self["fdv_usd"] = _to_float(fields.pop("fdv_usd", None))
        self["liquidity_usd"] = _to_float(fields.pop("liquidity_usd", None))
        self["volume_24h_usd"] = _to_float(fields.pop("volume_24h_usd", None))
        self["holder_count"] = _to_int(fields.pop("holder_count", None))
        self["top_holder_pct"] = _to_float(fields.pop("top_holder_pct", None))
        self["bundle_rate"] = _to_float(fields.pop("bundle_rate", None))
        self["rug_ratio"] = _to_float(fields.pop("rug_ratio", None))
        self["kol_count"] = _to_int(fields.pop("kol_count", None))
        self["smart_money_count"] = _to_int(fields.pop("smart_money_count", None))
        self["mcap_liq_ratio"] = _to_float(fields.pop("mcap_liq_ratio", None))
        self["fdv_mcap_ratio"] = _to_float(fields.pop("fdv_mcap_ratio", None))
        self["volume_mcap_ratio"] = _to_float(
            fields.pop("volume_mcap_ratio", None))
        self["risk_score"] = _to_float(fields.pop("risk_score", None))
        self["risk"] = fields.pop("risk", RISK_UNKNOWN)
        self["flags"] = list(fields.pop("flags", []) or [])
        self["available_fields"] = int(fields.pop("available_fields", 0))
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
        return (f"TokenRisk(mint={self.get('mint')!r}, "
                f"score={self.get('risk_score')!r}, risk={self.get('risk')!r})")


# ---------------------------------------------------------------------------
# Pure analysis
# ---------------------------------------------------------------------------


def _risk_level(score: Optional[float]) -> str:
    if score is None:
        return RISK_UNKNOWN
    if score >= RISK_EXTREME_SCORE:
        return RISK_EXTREME
    if score >= RISK_HIGH_SCORE:
        return RISK_HIGH
    if score >= RISK_MEDIUM_SCORE:
        return RISK_MEDIUM
    return RISK_LOW


def analyze_token_risk(intel: OnchainIntel | dict) -> TokenRisk:
    """Score an on-chain intel snapshot.  Explainable, additive flags only."""
    try:
        data = intel.to_dict() if isinstance(intel, OnchainIntel) else dict(intel or {})
    except Exception:  # pragma: no cover - defensive
        data = {}
    mint = str(data.get("mint") or "")

    mcap = _to_float(data.get("marketcap_usd"))
    fdv = _to_float(data.get("fdv_usd"))
    liquidity = _to_float(data.get("liquidity_usd"))
    volume = _to_float(data.get("volume_24h_usd"))
    holders = _to_int(data.get("holder_count"))
    top_pct = _to_float(data.get("top_holder_pct"))
    bundle = _to_float(_first(data.get("bundle_rate"), data.get("bundler_rate")))
    rug = _to_float(data.get("rug_ratio"))
    kol = _to_int(data.get("kol_count"))
    smart = _to_int(data.get("smart_money_count"))

    mcap = mcap if mcap is not None and mcap >= 0 else None
    fdv = fdv if fdv is not None and fdv >= 0 else None
    liquidity = liquidity if liquidity is not None and liquidity >= 0 else None
    volume = volume if volume is not None and volume >= 0 else None
    holders = holders if holders is not None and holders >= 0 else None
    top_pct = top_pct if top_pct is not None and 0 <= top_pct <= 100 else None
    bundle = bundle if bundle is not None and 0 <= bundle <= 1 else None
    rug = rug if rug is not None and 0 <= rug <= 1 else None

    mcap_liq = (mcap / liquidity) if mcap and liquidity and liquidity > 0 else None
    fdv_mcap = (fdv / mcap) if fdv and mcap and mcap > 0 else None
    vol_mcap = (volume / mcap) if volume is not None and mcap and mcap > 0 else None

    flags: list[str] = []
    score = 0.0

    def add(flag: str):
        nonlocal score
        flags.append(flag)
        score += WEIGHTS.get(flag, 0)

    # FDV / marketcap dilution.
    if fdv_mcap is not None:
        if fdv_mcap >= 5.0:
            add("extreme_fdv_dilution")
        elif fdv_mcap >= 3.0:
            add("high_fdv_dilution")
        elif fdv_mcap >= 1.5:
            add("fdv_dilution")

    # Liquidity depth.
    if liquidity is not None:
        if liquidity < 5_000:
            add("very_thin_liquidity")
        elif liquidity < 15_000:
            add("thin_liquidity")
        elif liquidity < 50_000:
            add("low_liquidity")

    # Marketcap relative to liquidity.
    if mcap_liq is not None:
        if mcap_liq >= 100:
            add("extreme_mcap_liq_ratio")
        elif mcap_liq >= 30:
            add("high_mcap_liq_ratio")

    # Holder concentration.
    if top_pct is not None:
        if top_pct >= 50:
            add("extreme_holder_concentration")
        elif top_pct >= 25:
            add("high_holder_concentration")
    if holders is not None:
        if holders < 100:
            add("very_low_holder_count")
        elif holders < 500:
            add("low_holder_count")

    # Bundle / rug signals.
    if bundle is not None:
        if bundle >= 0.30:
            add("high_bundle_rate")
        elif bundle >= 0.15:
            add("bundle_activity")
    if rug is not None:
        if rug >= 0.50:
            add("high_rug_ratio")
        elif rug >= 0.20:
            add("rug_activity")

    # Volume relative to marketcap.
    if vol_mcap is not None:
        if vol_mcap < 0.005:
            add("low_volume_ratio")
        elif vol_mcap < 0.01:
            add("weak_volume_ratio")

    available = sum(1 for x in (mcap, fdv, liquidity, volume, holders,
                                top_pct, bundle, rug) if x is not None)
    if available == 0:
        return TokenRisk(
            mint, flags=["no_data"], risk=RISK_UNKNOWN, risk_score=None,
            available_fields=0, confidence=CONFIDENCE_UNKNOWN,
            sources=list(data.get("sources") or []),
            provider=data.get("provider"),
            ts=float(data.get("timestamp") or time.time()),
        )

    score = min(100.0, round(score, 1))
    return TokenRisk(
        mint,
        marketcap_usd=mcap,
        fdv_usd=fdv,
        liquidity_usd=liquidity,
        volume_24h_usd=volume,
        holder_count=holders,
        top_holder_pct=top_pct,
        bundle_rate=bundle,
        rug_ratio=rug,
        kol_count=kol,
        smart_money_count=smart,
        mcap_liq_ratio=None if mcap_liq is None else round(mcap_liq, 2),
        fdv_mcap_ratio=None if fdv_mcap is None else round(fdv_mcap, 2),
        volume_mcap_ratio=None if vol_mcap is None else round(vol_mcap, 4),
        risk_score=score,
        risk=_risk_level(score),
        flags=flags,
        available_fields=available,
        confidence=str(data.get("confidence") or CONFIDENCE_UNKNOWN),
        sources=list(data.get("sources") or []),
        provider=data.get("provider"),
        ts=float(data.get("timestamp") or time.time()),
    )


def is_risk_acceptable(risk: TokenRisk | dict,
                       max_score: float = DEFAULT_MAX_RISK_SCORE) -> bool:
    """Advisory paper gate.  Unknown risk is **not** acceptable (fail-closed)."""
    try:
        data = risk.to_dict() if isinstance(risk, TokenRisk) else dict(risk or {})
        score = _to_float(data.get("risk_score"))
    except Exception:  # pragma: no cover - defensive
        return False
    if score is None:
        return False
    try:
        limit = float(max_score)
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_RISK_SCORE
    return score <= limit


risk_ok_for_paper = is_risk_acceptable


# ---------------------------------------------------------------------------
# Fetch helpers
# ---------------------------------------------------------------------------


def fetch_token_risk(mint: str, pool: Optional[str] = None,
                     sources: Optional[list[OnchainSource]] = None,
                     client: Optional[OnchainClient] = None) -> TokenRisk:
    """Fetch on-chain intel and score it.  Never raises."""
    intel = fetch_onchain_intel(mint=mint, pool=pool, sources=sources,
                                client=client)
    return analyze_token_risk(intel)


def safe_token_risk(mint: str, pool: Optional[str] = None,
                    sources: Optional[list[OnchainSource]] = None,
                    client: Optional[OnchainClient] = None) -> TokenRisk:
    """Fail-closed wrapper around :func:`fetch_token_risk`."""
    try:
        return fetch_token_risk(mint=mint, pool=pool, sources=sources,
                                client=client)
    except Exception:  # pragma: no cover - defensive
        return TokenRisk(mint or "", flags=["no_data"])


fetch_risk = safe_token_risk


# ---------------------------------------------------------------------------
# Persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_risk_table(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {RISK_TABLE} (
        analysis_id TEXT PRIMARY KEY,
        mint TEXT NOT NULL,
        ts REAL NOT NULL,
        marketcap_usd REAL,
        fdv_usd REAL,
        liquidity_usd REAL,
        volume_24h_usd REAL,
        holder_count INTEGER,
        top_holder_pct REAL,
        bundle_rate REAL,
        rug_ratio REAL,
        kol_count INTEGER,
        smart_money_count INTEGER,
        mcap_liq_ratio REAL,
        fdv_mcap_ratio REAL,
        volume_mcap_ratio REAL,
        risk_score REAL,
        risk TEXT NOT NULL DEFAULT 'unknown',
        flags_json TEXT,
        available_fields INTEGER NOT NULL DEFAULT 0,
        confidence TEXT NOT NULL DEFAULT 'unknown',
        sources_json TEXT,
        provider TEXT,
        raw_json TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_risk_mint ON {RISK_TABLE}(mint);
    CREATE INDEX IF NOT EXISTS idx_risk_ts ON {RISK_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_risk_level ON {RISK_TABLE}(risk);
    """)


def record_token_risk(analysis: TokenRisk | dict, db_path=DEFAULT_DB) -> str:
    """Persist a token risk profile.  Additive only: never deletes rows."""
    if isinstance(analysis, TokenRisk):
        data = analysis.to_dict()
    elif isinstance(analysis, dict):
        data = dict(analysis)
    else:
        raise ValueError("analysis must be TokenRisk or dict")
    mint = data.get("mint")
    if not mint:
        raise ValueError("mint is required")
    analysis_id = str(data.get("analysis_id") or uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_risk_table(con)
        con.execute(
            f"""INSERT OR IGNORE INTO {RISK_TABLE}
               (analysis_id, mint, ts, marketcap_usd, fdv_usd, liquidity_usd,
                volume_24h_usd, holder_count, top_holder_pct, bundle_rate,
                rug_ratio, kol_count, smart_money_count, mcap_liq_ratio,
                fdv_mcap_ratio, volume_mcap_ratio, risk_score, risk, flags_json,
                available_fields, confidence, sources_json, provider, raw_json,
                created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       ?, ?, ?, ?, ?, ?)""",
            (
                analysis_id,
                str(mint),
                float(data.get("ts") or time.time()),
                _to_float(data.get("marketcap_usd")),
                _to_float(data.get("fdv_usd")),
                _to_float(data.get("liquidity_usd")),
                _to_float(data.get("volume_24h_usd")),
                _to_int(data.get("holder_count")),
                _to_float(data.get("top_holder_pct")),
                _to_float(data.get("bundle_rate")),
                _to_float(data.get("rug_ratio")),
                _to_int(data.get("kol_count")),
                _to_int(data.get("smart_money_count")),
                _to_float(data.get("mcap_liq_ratio")),
                _to_float(data.get("fdv_mcap_ratio")),
                _to_float(data.get("volume_mcap_ratio")),
                _to_float(data.get("risk_score")),
                str(data.get("risk") or RISK_UNKNOWN),
                None if not data.get("flags") else json.dumps(list(data["flags"])),
                int(data.get("available_fields") or 0),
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


save_token_risk = record_token_risk


def get_token_risk(analysis_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_risk_table(con)
        row = con.execute(
            f"SELECT * FROM {RISK_TABLE} WHERE analysis_id=?", (analysis_id,)
        ).fetchone()
        return _decode_row(dict(row)) if row else None
    finally:
        con.close()


def latest_token_risk(mint: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_risk_table(con)
        row = con.execute(
            f"SELECT * FROM {RISK_TABLE} WHERE mint=? ORDER BY ts DESC LIMIT 1",
            (str(mint),),
        ).fetchone()
        return _decode_row(dict(row)) if row else None
    finally:
        con.close()


def risk_summary(db_path=DEFAULT_DB, period: Optional[float] = None) -> dict:
    con = connect(db_path)
    try:
        _ensure_risk_table(con)
        where, params = "", ()
        if period is not None:
            where = " WHERE ts > ?"
            params = (time.time() - float(period),)
        total = con.execute(
            f"SELECT COUNT(*) FROM {RISK_TABLE}{where}", params
        ).fetchone()[0]
        by_risk = {r[0]: r[1] for r in con.execute(
            f"SELECT risk, COUNT(*) FROM {RISK_TABLE}{where} GROUP BY risk",
            params,
        ).fetchall()}
        avg = con.execute(
            f"SELECT AVG(risk_score) FROM {RISK_TABLE}{where}", params
        ).fetchone()[0]
        latest = con.execute(
            f"SELECT * FROM {RISK_TABLE}{where} ORDER BY ts DESC LIMIT 1", params
        ).fetchone()
        return {
            "total": total,
            "by_risk": by_risk,
            "avg_risk_score": None if avg is None else round(float(avg), 1),
            "high_risk_count": by_risk.get(RISK_HIGH, 0)
            + by_risk.get(RISK_EXTREME, 0),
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


class TokenRiskAnalyzer:
    """Fetch, score, persist and read token risk profiles."""

    def __init__(self, sources: Optional[list[OnchainSource]] = None,
                 client: Optional[OnchainClient] = None,
                 db_path=DEFAULT_DB):
        self.sources = sources
        self.client = client
        self.db_path = db_path

    def analyze(self, intel: OnchainIntel | dict) -> TokenRisk:
        return analyze_token_risk(intel)

    def fetch(self, mint: str, pool: Optional[str] = None) -> TokenRisk:
        return fetch_token_risk(mint=mint, pool=pool, sources=self.sources,
                                client=self.client)

    def safe_fetch(self, mint: str, pool: Optional[str] = None) -> TokenRisk:
        return safe_token_risk(mint=mint, pool=pool, sources=self.sources,
                               client=self.client)

    def record(self, analysis: TokenRisk | dict) -> str:
        return record_token_risk(analysis, db_path=self.db_path)

    def latest(self, mint: str) -> Optional[dict]:
        return latest_token_risk(mint, db_path=self.db_path)

    def summary(self, period: Optional[float] = None) -> dict:
        return risk_summary(db_path=self.db_path, period=period)


def risk_for_decision(mint: str, pool: Optional[str] = None,
                      db_path=DEFAULT_DB) -> dict:
    """Advisory risk snapshot for a decision.  Never authorizes a trade."""
    analysis = safe_token_risk(mint=mint, pool=pool)
    try:
        record_token_risk(analysis, db_path=db_path)
    except Exception:  # pragma: no cover - persistence is best-effort
        pass
    result = analysis.to_dict()
    result["acceptable"] = is_risk_acceptable(analysis)
    return result


__all__ = [
    "RISK_VERSION", "RISK_TABLE",
    "RISK_LOW", "RISK_MEDIUM", "RISK_HIGH", "RISK_EXTREME", "RISK_UNKNOWN",
    "DEFAULT_MAX_RISK_SCORE",
    "TokenRisk", "TokenRiskAnalyzer",
    "analyze_token_risk", "is_risk_acceptable", "risk_ok_for_paper",
    "fetch_token_risk", "safe_token_risk", "fetch_risk",
    "record_token_risk", "save_token_risk", "get_token_risk",
    "latest_token_risk", "risk_summary", "risk_for_decision",
]
