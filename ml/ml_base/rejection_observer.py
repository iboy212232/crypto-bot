"""False Rejection Analysis — passive observation of rejected tokens over time.

This module observes tokens that were rejected by the bot (recorded in the
`rejections` table from Stage 1) at fixed horizons (5, 15, 30, 60 minutes)
after rejection.  It NEVER calls buy/sell or creates positions.  It is a
read-only observer that records price/liquidity snapshots and classifies
outcomes for later filter-quality review.

All scheduling is persisted in SQLite so it survives restarts.
"""

# Spis treści (główne elementy):
# - _ensure_table
# - schedule_observations
# - get_pending_observations
# - classify_outcome
# - record_observation
# - expire_stale
# - process_pending
# - observer_summary
# - schedule_from_rejections
# - RejectionObserver
# - schedule_from_rejection



import json
import sqlite3
import time
import uuid
from typing import Callable, Optional

import requests

from .store import connect, DEFAULT_DB
from .market_cache import SourceBackoff, TTLCache

# E3: obserwator pyta najpierw DexScreenera (mniej 429), GeckoTerminal tylko jako uzupełnienie.
DEXSCREENER_PAIR_URL = "https://api.dexscreener.com/latest/dex/pairs/solana/"
GECKO_POOL_URL = "https://api.geckoterminal.com/api/v2/networks/solana/pools/"
POOL_CACHE_TTL_SEC = 30.0
GECKO_BACKOFF_SEC = 60.0

# Horizons in minutes
HORIZONS_MIN = (5, 15, 30, 60)

# Outcome classification constants
OUTCOME_OBSERVED = "OBSERVED"
OUTCOME_UNKNOWN = "UNKNOWN"
OUTCOME_DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
OUTCOME_TOKEN_NOT_FOUND = "TOKEN_NOT_FOUND"
OUTCOME_OBSERVATION_EXPIRED = "OBSERVATION_EXPIRED"

OUTCOMES = (
    OUTCOME_OBSERVED,
    OUTCOME_UNKNOWN,
    OUTCOME_DATA_UNAVAILABLE,
    OUTCOME_TOKEN_NOT_FOUND,
    OUTCOME_OBSERVATION_EXPIRED,
)

# Default max active observations (limit API load)
DEFAULT_MAX_ACTIVE = 200

# Default backoff / timeout for price fetches
DEFAULT_FETCH_TIMEOUT_SEC = 10.0


def _ensure_table(con):
    """Create the observation_schedules (and rejections if missing) tables (additive)."""
    con.executescript("""
    CREATE TABLE IF NOT EXISTS rejections (
        rejection_id TEXT PRIMARY KEY,
        mint TEXT,
        pool TEXT,
        detected_at REAL NOT NULL,
        source TEXT,
        stage TEXT,
        reason_code TEXT NOT NULL,
        reason_text TEXT,
        provider TEXT,
        metadata_json TEXT,
        schema_version INTEGER NOT NULL DEFAULT 1,
        dedup_key TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE TABLE IF NOT EXISTS observation_schedules (
        schedule_id TEXT PRIMARY KEY,
        rejection_id TEXT,
        mint TEXT NOT NULL,
        pool TEXT,
        horizon_min INTEGER NOT NULL,
        scheduled_at REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        observed_at REAL,
        price_usd REAL,
        liquidity_usd REAL,
        outcome TEXT,
        metadata_json TEXT,
        created_at REAL NOT NULL,
        UNIQUE(rejection_id, horizon_min)
    );
    CREATE INDEX IF NOT EXISTS idx_obs_status ON observation_schedules(status);
    CREATE INDEX IF NOT EXISTS idx_obs_scheduled ON observation_schedules(scheduled_at);
    CREATE INDEX IF NOT EXISTS idx_obs_mint ON observation_schedules(mint);
    """)


def schedule_observations(
    rejection_id: str,
    mint: str,
    pool: Optional[str] = None,
    detected_at: Optional[float] = None,
    db_path=DEFAULT_DB,
    max_active: int = DEFAULT_MAX_ACTIVE,
) -> list[str]:
    """Schedule 4 observations (5/15/30/60 min) for a rejected token.

    Returns list of schedule_ids created.  Deduplicates by (rejection_id, horizon).
    Respects max_active limit (won't schedule if too many pending).
    """
    if not mint or not str(mint).strip():
        raise ValueError("mint is required")
    now = time.time()
    base_ts = float(detected_at if detected_at is not None else now)
    con = connect(db_path)
    try:
        _ensure_table(con)
        # Check active count
        active = con.execute(
            "SELECT COUNT(*) FROM observation_schedules WHERE status='pending'"
        ).fetchone()[0]
        if active >= max_active:
            return []
        created = []
        for h in HORIZONS_MIN:
            sid = str(uuid.uuid4())
            sched_at = base_ts + h * 60.0
            try:
                con.execute(
                    """INSERT INTO observation_schedules
                       (schedule_id, rejection_id, mint, pool, horizon_min,
                        scheduled_at, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
                    (sid, rejection_id, str(mint), pool, h, sched_at, now),
                )
                created.append(sid)
            except sqlite3.IntegrityError:
                # Already scheduled for this rejection+horizon — skip
                pass
        con.commit()
        return created
    finally:
        con.close()


def get_pending_observations(
    now: Optional[float] = None,
    limit: int = 50,
    db_path=DEFAULT_DB,
) -> list[dict]:
    """Return pending observations due at or before *now*."""
    now = float(now if now is not None else time.time())
    con = connect(db_path)
    try:
        _ensure_table(con)
        rows = con.execute(
            """SELECT schedule_id, rejection_id, mint, pool, horizon_min,
                      scheduled_at, created_at
               FROM observation_schedules
               WHERE status='pending' AND scheduled_at <= ?
               ORDER BY scheduled_at ASC
               LIMIT ?""",
            (now, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def classify_outcome(
    price_usd: Optional[float],
    liquidity_usd: Optional[float],
    token_found: bool,
    data_available: bool,
    expired: bool = False,
    baseline_price: Optional[float] = None,
) -> str:
    """Classify an observation outcome.

    - OBSERVATION_EXPIRED: scheduled time passed without observation
    - TOKEN_NOT_FOUND: token no longer exists / not found
    - DATA_UNAVAILABLE: source didn't return data
    - UNKNOWN: data present but can't determine meaningful comparison
    - OBSERVED: data successfully collected
    """
    if expired:
        return OUTCOME_OBSERVATION_EXPIRED
    if not token_found:
        return OUTCOME_TOKEN_NOT_FOUND
    if not data_available:
        return OUTCOME_DATA_UNAVAILABLE
    if price_usd is None:
        return OUTCOME_UNKNOWN
    return OUTCOME_OBSERVED


def record_observation(
    schedule_id: str,
    price_usd: Optional[float],
    liquidity_usd: Optional[float],
    outcome: str,
    metadata: Optional[dict] = None,
    db_path=DEFAULT_DB,
) -> bool:
    """Record the result of a single observation.  Returns True on success."""
    if outcome not in OUTCOMES:
        raise ValueError(f"Unknown outcome: {outcome}")
    now = time.time()
    con = connect(db_path)
    try:
        _ensure_table(con)
        cur = con.execute(
            """UPDATE observation_schedules
               SET status='done', observed_at=?, price_usd=?, liquidity_usd=?,
                   outcome=?, metadata_json=?
               WHERE schedule_id=? AND status='pending'""",
            (
                now,
                price_usd,
                liquidity_usd,
                outcome,
                None if metadata is None else json.dumps(metadata),
                schedule_id,
            ),
        )
        con.commit()
        return cur.rowcount == 1
    finally:
        con.close()


def expire_stale(
    max_age_sec: float = 3600.0,
    db_path=DEFAULT_DB,
) -> int:
    """Mark pending observations older than max_age_sec as expired.

    Returns number of expired rows.
    """
    now = time.time()
    cutoff = now - max_age_sec
    con = connect(db_path)
    try:
        _ensure_table(con)
        cur = con.execute(
            """UPDATE observation_schedules
               SET status='done', observed_at=?, outcome=?
               WHERE status='pending' AND scheduled_at < ?""",
            (now, OUTCOME_OBSERVATION_EXPIRED, cutoff),
        )
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def process_pending(
    fetch_price: Callable[[str, Optional[str]], tuple[Optional[float], Optional[float], bool, bool]],
    now: Optional[float] = None,
    limit: int = 50,
    db_path=DEFAULT_DB,
    timeout_sec: float = DEFAULT_FETCH_TIMEOUT_SEC,
) -> dict:
    """Process all pending observations due now.

    *fetch_price* is a callable (mint, pool) -> (price_usd, liquidity_usd, token_found, data_available).
    Returns a summary dict with counts.
    """
    now = float(now if now is not None else time.time())
    pending = get_pending_observations(now=now, limit=limit, db_path=db_path)
    processed = 0
    expired = 0
    outcomes: dict[str, int] = {o: 0 for o in OUTCOMES}
    for obs in pending:
        sched_at = obs["scheduled_at"]
        # Check if observation is too late (expired)
        age = now - sched_at
        if age > 3600.0:  # more than 1 hour past due → expired
            record_observation(
                obs["schedule_id"],
                None,
                None,
                OUTCOME_OBSERVATION_EXPIRED,
                db_path=db_path,
            )
            expired += 1
            outcomes[OUTCOME_OBSERVATION_EXPIRED] += 1
            continue
        try:
            price, liq, found, avail = fetch_price(obs["mint"], obs.get("pool"))
        except Exception:
            price, liq, found, avail = None, None, False, False
        outcome = classify_outcome(price, liq, found, avail)
        record_observation(
            obs["schedule_id"],
            price,
            liq,
            outcome,
            metadata={"horizon_min": obs["horizon_min"]},
            db_path=db_path,
        )
        processed += 1
        outcomes[outcome] += 1
    return {
        "processed": processed,
        "expired": expired,
        "total_due": len(pending),
        "outcomes": outcomes,
    }


def observer_summary(db_path=DEFAULT_DB, period: Optional[int] = None) -> dict:
    """Return a summary of observation results.

    If *period* is given (seconds), only include observations from the last
    *period* seconds.
    """
    con = connect(db_path)
    try:
        _ensure_table(con)
        where = ""
        params = ()
        if period is not None:
            cutoff = time.time() - period
            where = " WHERE observed_at > ?"
            params = (cutoff,)
        # Outcome counts
        rows = con.execute(
            f"SELECT outcome, COUNT(*) AS cnt FROM observation_schedules{where} GROUP BY outcome",
            params,
        ).fetchall()
        by_outcome = {r[0]: r[1] for r in rows if r[0] is not None}
        # Pending count
        pending = con.execute(
            "SELECT COUNT(*) FROM observation_schedules WHERE status='pending'"
        ).fetchone()[0]
        # By horizon
        rows2 = con.execute(
            f"SELECT horizon_min, outcome, COUNT(*) AS cnt FROM observation_schedules{where} GROUP BY horizon_min, outcome",
            params,
        ).fetchall()
        by_horizon: dict[int, dict[str, int]] = {}
        for r in rows2:
            h = r[0]
            by_horizon.setdefault(h, {})
            by_horizon[h][r[1]] = r[2]
        # By rejection reason (join with rejections table)
        try:
            rows3 = con.execute(
                f"""SELECT r.reason_code, o.outcome, COUNT(*) AS cnt
                    FROM observation_schedules o
                    JOIN rejections r ON o.rejection_id = r.rejection_id
                    {where.replace('observed_at', 'o.observed_at') if where else ''}
                    GROUP BY r.reason_code, o.outcome""",
                params,
            ).fetchall()
            by_reason: dict[str, dict[str, int]] = {}
            for r in rows3:
                by_reason.setdefault(r[0], {})
                by_reason[r[0]][r[1]] = r[2]
        except sqlite3.OperationalError:
            by_reason = {}
        total_done = sum(by_outcome.values())
        return {
            "total_observed": total_done,
            "pending": pending,
            "by_outcome": by_outcome,
            "by_horizon": by_horizon,
            "by_reason": by_reason,
            "unknown_count": by_outcome.get(OUTCOME_UNKNOWN, 0),
            "data_unavailable_count": by_outcome.get(OUTCOME_DATA_UNAVAILABLE, 0),
            "token_not_found_count": by_outcome.get(OUTCOME_TOKEN_NOT_FOUND, 0),
            "expired_count": by_outcome.get(OUTCOME_OBSERVATION_EXPIRED, 0),
            "observed_count": by_outcome.get(OUTCOME_OBSERVED, 0),
        }
    finally:
        con.close()


def schedule_from_rejections(
    db_path=DEFAULT_DB,
    limit: int = 100,
) -> dict:
    """Scan recent rejections and schedule observations for unscheduled ones.

    Returns counts of scheduled/rejected.
    """
    con = connect(db_path)
    try:
        _ensure_table(con)
        # Find rejections without any scheduled observations
        rows = con.execute(
            """SELECT r.rejection_id, r.mint, r.pool, r.detected_at
               FROM rejections r
               LEFT JOIN observation_schedules o ON r.rejection_id = o.rejection_id
               WHERE o.schedule_id IS NULL
               ORDER BY r.detected_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    finally:
        con.close()

    scheduled_total = 0
    for row in rows:
        sids = schedule_observations(
            rejection_id=row["rejection_id"],
            mint=row["mint"],
            pool=row["pool"],
            detected_at=row["detected_at"],
            db_path=db_path,
        )
        scheduled_total += len(sids)
    return {"rejections_scanned": len(rows), "observations_scheduled": scheduled_total}

class RejectionObserver:
    """Small stateful facade for the passive observation pipeline.

    The bot calls :meth:`schedule` when it rejects a token and :meth:`run_due`
    from its main loop.  The observer only fetches public price/liquidity data;
    it never buys, sells or changes position sizing.
    """

    def __init__(self, db_path=DEFAULT_DB, fetch_json=None):
        self.db_path = db_path
        # fetch_json(pool_id) -> parsed GeckoTerminal JSON, injectable for tests
        self._fetch_json = fetch_json
        self._cache = TTLCache()
        self._backoff = SourceBackoff()

    def _fetch_dexscreener(self, pool):
        """Znormalizowany wynik DexScreenera: (price, liquidity) albo None."""
        try:
            response = requests.get(DEXSCREENER_PAIR_URL + str(pool),
                                    timeout=DEFAULT_FETCH_TIMEOUT_SEC)
            if response.status_code == 429:
                self._backoff.penalize("dexscreener", 30.0)
                return None
            if response.status_code != 200:
                return None
            pairs = (response.json() or {}).get("pairs") or []
            if not pairs:
                return None
            pair = pairs[0]
            price = float(pair.get("priceUsd"))
            liquidity = float((pair.get("liquidity") or {}).get("usd"))
            return {"data": {"attributes": {"base_token_price_usd": price,
                                            "reserve_in_usd": liquidity}}}
        except Exception:
            return None

    def _fetch_pool(self, pool):
        """Return one GeckoTerminal pool payload, or None when unavailable."""
        if self._fetch_json is not None:
            try:
                return self._fetch_json(pool)
            except Exception:
                return None
        key = ("pool", str(pool))

        def fetch():
            if not self._backoff.blocked("dexscreener"):
                payload = self._fetch_dexscreener(pool)
                if payload:
                    return payload
            if self._backoff.blocked("geckoterminal"):
                return None
            try:
                response = requests.get(GECKO_POOL_URL + str(pool),
                                        timeout=DEFAULT_FETCH_TIMEOUT_SEC)
                if response.status_code == 429:
                    self._backoff.penalize("geckoterminal", GECKO_BACKOFF_SEC)
                    return None
                if response.status_code != 200:
                    return None
                return response.json()
            except Exception:
                return None

        return self._cache.get_or_fetch(key, POOL_CACHE_TTL_SEC, fetch)

    def _fetch_price(self, mint, pool):
        """(price_usd, liquidity_usd, token_found, data_available) for one token."""
        payload = self._fetch_pool(pool) if pool else None
        if not payload:
            return None, None, False, False
        data = payload.get("data") or {}
        attrs = data.get("attributes") or {}
        price = attrs.get("base_token_price_usd")
        liquidity = attrs.get("reserve_in_usd")
        try:
            price = float(price) if price is not None else None
        except (TypeError, ValueError):
            price = None
        try:
            liquidity = float(liquidity) if liquidity is not None else None
        except (TypeError, ValueError):
            liquidity = None
        token_found = bool(data)
        data_available = price is not None and liquidity is not None
        return price, liquidity, token_found, data_available

    def schedule(self, mint, *, pool=None, rejection_id=None, source=None,
                 stage=None, reason_code=None, detected_at=None):
        """Schedule 5/15/30/60-minute observations for a rejected token."""
        if rejection_id is None:
            return []
        try:
            return schedule_observations(
                rejection_id=rejection_id,
                mint=mint,
                pool=pool,
                detected_at=detected_at,
                db_path=self.db_path,
            )
        except Exception:
            return []

    def run_due(self, limit=50):
        """Process observations whose scheduled time has passed."""
        try:
            stats = process_pending(
                self._fetch_price,
                now=None,
                limit=limit,
                db_path=self.db_path,
            )
            outcomes = stats.get("outcomes", {})
            return {
                "due": stats.get("total_due", 0),
                "observed": stats.get("processed", 0),
                "data_unavailable": outcomes.get(OUTCOME_DATA_UNAVAILABLE, 0),
                "unknown": outcomes.get(OUTCOME_UNKNOWN, 0),
                "expired": stats.get("expired", 0),
            }
        except Exception:
            return {"due": 0, "observed": 0, "data_unavailable": 0,
                    "unknown": 0, "expired": 0}

    def status(self, period=None):
        """Return aggregate observation counts (optionally for a time window)."""
        try:
            return observer_summary(db_path=self.db_path, period=period)
        except Exception:
            return {}


def schedule_from_rejection(mint, *, pool=None, rejection_id=None, source=None,
                            stage=None, reason_code=None, detected_at=None,
                            db_path=DEFAULT_DB):
    """Convenience wrapper used by the bot when a token is rejected."""
    if rejection_id is None:
        return []
    try:
        return schedule_observations(
            rejection_id=rejection_id,
            mint=mint,
            pool=pool,
            detected_at=detected_at,
            db_path=db_path,
        )
    except Exception:
        return []
