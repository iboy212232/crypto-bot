"""Copy Trading — PAPER execution adapter and position manager.

This module is the *only* Paper fill source for copy trading. It consumes
risk-approved copy decisions and real, quote-only Jupiter quotes, then records
a deterministic simulated fill in a ledger that is completely separate from
any Live state. No keypair, signer, transaction builder, RPC send or wallet
balance mutation exists here.

Design rules (fail-closed):

* a fill requires an explicit ``COPY_*`` decision with ``risk_approved is True``;
* a fill requires a fresh, acceptable quote whose exact mint/amount matches the
  decision; there is no fill at mark price;
* slippage and latency are explicit, stored assumptions;
* a replay of the same decision cannot create a second fill;
* positions and PnL are restored from SQLite, not from process memory.
"""

import json
import time
import uuid
from typing import Any, Optional

from .store import connect, DEFAULT_DB
from .copy_trading import (
    DECISION_COPY_BUY, DECISION_COPY_SELL, DECISION_COPY_PARTIAL_SELL,
    DECISION_IGNORE, DECISION_REJECT_RISK, MODE_PAPER, SOL_MINT, LAMPORTS_PER_SOL,
    COPY_DECISIONS_TABLE, EVENT_SELL, EVENT_REDUCE, EVENT_CLOSE,
    REASON_DATA_UNAVAILABLE, REASON_FINALITY_UNKNOWN, REASON_NO_SIZING_DATA,
    _ensure_copy_tables, _to_float,
)


PAPER_SCHEMA_VERSION = 2
PAPER_FILL_TABLE = "copy_paper_fills"
PAPER_POSITIONS_TABLE = "copy_paper_positions"
PAPER_LEDGER_TABLE = "copy_paper_ledger"

FILL_STATUS_FILLED = "FILLED"
FILL_PROVENANCE = "PAPER_SIMULATED"

POSITION_OPEN = "OPEN"
POSITION_PARTIAL = "PARTIALLY_CLOSED"
POSITION_CLOSED = "CLOSED"
POSITION_EXIT_BLOCKED = "EXIT_BLOCKED"

COPYABLE_DECISIONS = frozenset((
    DECISION_COPY_BUY, DECISION_COPY_SELL, DECISION_COPY_PARTIAL_SELL,
))

DEFAULT_DETECTION_LATENCY_SEC = 2.0
DEFAULT_EXECUTION_LATENCY_SEC = 1.0
DEFAULT_SLIPPAGE_HAIRCUT_BPS = 50.0
DEFAULT_MAX_QUOTE_AGE_SEC = 10.0

R_NOT_APPROVED = "PAPER_NOT_RISK_APPROVED"
R_MODE_MISMATCH = "PAPER_MODE_MISMATCH"
R_UNSUPPORTED_DECISION = "PAPER_UNSUPPORTED_DECISION"
R_NO_QUOTE = "PAPER_NO_QUOTE"
R_QUOTE_STALE = "PAPER_QUOTE_STALE"
R_QUOTE_MISMATCH = "PAPER_QUOTE_MISMATCH"
R_QUOTE_UNSAFE = "PAPER_QUOTE_UNSAFE"
R_NO_POSITION = "PAPER_NO_POSITION"
R_INSUFFICIENT_QTY = "PAPER_INSUFFICIENT_QTY"
R_PERSIST_FAILED = "PAPER_PERSIST_FAILED"
R_FILLED = "PAPER_FILLED"


class PaperFill(dict):
    """One simulated fill. Mirrors keys as attributes for callers."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(kwargs)
        self.__dict__.update(kwargs)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def to_dict(self) -> dict:
        return dict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, default=str)


def _begin_write(con) -> None:
    """Begin an immediate write transaction (SQLite) or a normal one (PG)."""
    backend = str(getattr(con, "backend", "sqlite") or "sqlite").lower()
    stmt = "BEGIN" if "postgres" in backend else "BEGIN IMMEDIATE"
    try:
        con.execute(stmt)
    except Exception as exc:  # noqa: BLE001 - adapters differ
        msg = str(exc).lower()
        if ("cannot start a transaction within a transaction" not in msg
                and "transaction is active" not in msg
                and "there is already a transaction in progress" not in msg):
            raise


def _ensure_paper_tables(con) -> None:
    """Additive schema creation. Call before opening a write transaction."""
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {PAPER_FILL_TABLE} (
        fill_id TEXT PRIMARY KEY,
        decision_id TEXT NOT NULL UNIQUE,
        event_id TEXT,
        signal_id TEXT,
        address TEXT,
        mint TEXT,
        side TEXT NOT NULL,
        qty_raw TEXT,
        quote_id TEXT,
        input_mint TEXT,
        output_mint TEXT,
        quote_amount_raw TEXT,
        quote_out_amount_raw TEXT,
        slippage_haircut_bps REAL,
        detection_latency_sec REAL,
        execution_latency_sec REAL,
        fee_lamports REAL,
        fee_usd REAL,
        slippage_cost_sol REAL,
        cost_sol REAL,
        gross_pnl_sol REAL,
        realized_pnl_sol REAL,
        status TEXT,
        assumptions TEXT,
        provenance TEXT,
        created_at REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_paper_fills_event ON {PAPER_FILL_TABLE}(event_id);
    CREATE INDEX IF NOT EXISTS idx_paper_fills_address ON {PAPER_FILL_TABLE}(address);

    CREATE TABLE IF NOT EXISTS {PAPER_POSITIONS_TABLE} (
        position_id TEXT PRIMARY KEY,
        address TEXT NOT NULL,
        mint TEXT NOT NULL,
        qty_raw TEXT NOT NULL,
        avg_entry_sol REAL,
        realized_pnl_sol REAL NOT NULL DEFAULT 0,
        fees_sol REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        opened_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        UNIQUE(address, mint)
    );

    CREATE TABLE IF NOT EXISTS {PAPER_LEDGER_TABLE} (
        entry_id TEXT PRIMARY KEY,
        ts REAL NOT NULL,
        fill_id TEXT,
        decision_id TEXT,
        event_id TEXT,
        address TEXT,
        mint TEXT,
        action TEXT NOT NULL,
        qty_raw TEXT,
        sol_delta REAL,
        fee_sol REAL,
        gross_pnl_sol REAL,
        realized_pnl_sol REAL,
        provenance TEXT,
        detail TEXT,
        schema_version INTEGER NOT NULL DEFAULT {PAPER_SCHEMA_VERSION}
    );
    CREATE INDEX IF NOT EXISTS idx_paper_ledger_ts ON {PAPER_LEDGER_TABLE}(ts);
    """)


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _quote_is_usable(quote, sizing: dict, max_age_sec: float) -> tuple[bool, list[str]]:
    if quote is None:
        return False, [R_NO_QUOTE]
    q = dict(quote)
    reasons: list[str] = []
    if str(q.get("status")) != "OK" or not q.get("acceptable"):
        reasons.append(R_NO_QUOTE)
        reasons.extend(str(r) for r in (q.get("reason_codes") or []))
    if bool(q.get("signable")) or bool(q.get("taker_sent")):
        reasons.append(R_QUOTE_UNSAFE)
    for key in ("amount_raw", "input_mint", "output_mint"):
        if str(q.get(key)) != str(sizing.get(key)):
            reasons.append(R_QUOTE_MISMATCH)
            break
    try:
        age_ms = float(q.get("quote_age_ms") or 0)
    except (TypeError, ValueError):
        age_ms = 0.0
    if age_ms > float(max_age_sec) * 1000:
        reasons.append(R_QUOTE_STALE)
    out_raw = q.get("out_amount_raw")
    try:
        out_raw = int(out_raw)
    except (TypeError, ValueError):
        out_raw = 0
    if out_raw <= 0:
        reasons.append(R_NO_QUOTE)
    return not reasons, reasons


def _fee_lamports(quote, mint: str) -> tuple[float, dict]:
    """Extract explicit quote fees; feeBps is informational, not added twice."""
    q = dict(quote)
    total = 0.0
    detail: dict[str, Any] = {}
    for key in ("signature_fee_lamports", "prioritization_fee_lamports",
                "rent_fee_lamports"):
        val = _to_float(q.get(key))
        if val is not None and val > 0:
            total += val
            detail[key] = val
    platform = q.get("platform_fee")
    if isinstance(platform, dict):
        amount = _to_float(platform.get("amount"))
        p_mint = platform.get("mint")
        if amount is not None and amount > 0 and (
                p_mint is None or str(p_mint) == str(mint)):
            total += amount
            detail["platform_fee_lamports"] = amount
    detail["fee_bps"] = q.get("fee_bps")
    return total, detail


def _load_position(con, address: str, mint: str) -> Optional[dict]:
    row = con.execute(
        f"SELECT * FROM {PAPER_POSITIONS_TABLE} WHERE address=? AND mint=?",
        (str(address), str(mint)),
    ).fetchone()
    return dict(row) if row is not None else None


def _upsert_position(con, address: str, mint: str, qty_raw: int,
                     avg_entry_sol: float, realized_delta: float,
                     fee_delta: float, status: str, ts: float) -> None:
    row = _load_position(con, address, mint)
    if row is None:
        con.execute(
            f"""INSERT INTO {PAPER_POSITIONS_TABLE}
                (position_id, address, mint, qty_raw, avg_entry_sol,
                 realized_pnl_sol, fees_sol, status, opened_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (str(uuid.uuid4()), str(address), str(mint), str(int(qty_raw)),
             float(avg_entry_sol), float(realized_delta), float(fee_delta),
             status, ts, ts),
        )
        return
    new_qty = max(0, int(row.get("qty_raw") or 0) + int(qty_raw))
    prev_qty = max(0, int(row.get("qty_raw") or 0))
    if qty_raw > 0 and prev_qty > 0:
        old_avg = float(row.get("avg_entry_sol") or 0.0)
        avg = (old_avg * prev_qty + float(avg_entry_sol) * int(qty_raw)) / new_qty
    elif qty_raw > 0:
        avg = float(avg_entry_sol)
    else:
        avg = float(row.get("avg_entry_sol") or 0.0)
    if new_qty == 0:
        status = POSITION_CLOSED
        avg = 0.0
    elif status == POSITION_OPEN and prev_qty > 0:
        status = POSITION_OPEN
    con.execute(
        f"""UPDATE {PAPER_POSITIONS_TABLE} SET qty_raw=?, avg_entry_sol=?,
            realized_pnl_sol=?, fees_sol=?, status=?, updated_at=?
            WHERE position_id=?""",
        (str(new_qty), float(avg),
         float(row.get("realized_pnl_sol") or 0.0) + float(realized_delta),
         float(row.get("fees_sol") or 0.0) + float(fee_delta),
         status, ts, row["position_id"]),
    )


class PaperExecutionAdapter:
    """Execute approved decisions as explicit simulated fills only."""

    def __init__(self, db_path=DEFAULT_DB,
                 detection_latency_sec: float = DEFAULT_DETECTION_LATENCY_SEC,
                 execution_latency_sec: float = DEFAULT_EXECUTION_LATENCY_SEC,
                 slippage_haircut_bps: float = DEFAULT_SLIPPAGE_HAIRCUT_BPS,
                 now=None) -> None:
        self.db_path = db_path
        self.detection_latency_sec = max(0.0, float(detection_latency_sec))
        self.execution_latency_sec = max(0.0, float(execution_latency_sec))
        self.slippage_haircut_bps = max(0.0, float(slippage_haircut_bps))
        self.now = now or time.time

    def execute(self, decision, quote=None, context=None, now=None) -> PaperFill:
        """Return a PaperFill; an unfilled result carries reason codes."""
        d = dict(decision) if isinstance(decision, dict) else dict(_get(decision, "to_dict", lambda: {})())
        ts = float(self.now() if now is None else now)
        ctx = dict(context or {})
        base = {
            "decision_id": d.get("decision_id"),
            "event_id": d.get("event_id"),
            "signal_id": d.get("signal_id"),
            "address": d.get("address"),
        }
        side_decision = d.get("decision")
        sizing = dict(d.get("sizing") or {})
        if side_decision not in COPYABLE_DECISIONS:
            return PaperFill(status="NO_FILL", reason_codes=[R_UNSUPPORTED_DECISION], **base)
        if str(d.get("mode")) != MODE_PAPER or d.get("risk_approved") is not True:
            return PaperFill(status="NO_FILL", reason_codes=[R_NOT_APPROVED], **base)
        is_buy = side_decision == DECISION_COPY_BUY
        side = "BUY" if is_buy else "SELL"
        q = dict(quote or d.get("quote") or {})
        if not q:
            q = dict(ctx.get("quotes", {}).get(d.get("event_id")) or {})
        max_age = float(ctx.get("max_quote_age_sec", DEFAULT_MAX_QUOTE_AGE_SEC))
        ok, reasons = _quote_is_usable(q, sizing, max_age)
        if not ok:
            return PaperFill(status="NO_FILL", reason_codes=reasons, **base)

        qty_raw = int(sizing.get("amount_raw") or q.get("amount_raw"))
        quote_in = int(q.get("amount_raw") or 0)
        quote_out = int(q.get("out_amount_raw") or 0)
        haircut = float(ctx.get("slippage_haircut_bps", self.slippage_haircut_bps))
        haircut_frac = min(1.0, max(0.0, haircut / 10000.0))
        fee_lamports, fee_detail = _fee_lamports(q, SOL_MINT)
        fee_sol = fee_lamports / LAMPORTS_PER_SOL
        mint = str(sizing.get("output_mint") if is_buy else sizing.get("input_mint"))
        base.update({
            "mint": mint, "side": side, "provenance": FILL_PROVENANCE,
            "quote_id": q.get("quote_id"),
            "input_mint": sizing.get("input_mint"),
            "output_mint": sizing.get("output_mint"),
            "quote_amount_raw": str(quote_in),
            "quote_out_amount_raw": str(quote_out),
        })

        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            existing = con.execute(
                f"SELECT * FROM {PAPER_FILL_TABLE} WHERE decision_id=?",
                (d.get("decision_id"),),
            ).fetchone()
            if existing is not None:
                out = dict(existing)
                out["replay"] = True
                return PaperFill(**out)
            _begin_write(con)
            if is_buy:
                # The decision may have waited while another writer committed.
                limits = (d.get("risk_result") or {}).get("limits") or {}
                if "max_open" in limits and "max_exposure_sol" in limits:
                    if getattr(con, "backend", "") == "postgres":
                        con.execute(f"LOCK TABLE {PAPER_POSITIONS_TABLE} IN SHARE ROW EXCLUSIVE MODE")
                    if "initial_cash_sol" in limits:
                        # v1 BUY cash flow did not include its explicit fee.
                        flow = con.execute(
                            f"SELECT COALESCE(SUM(sol_delta - CASE WHEN action='BUY' AND schema_version=1 "
                            f"THEN fee_sol ELSE 0 END),0) AS net FROM {PAPER_LEDGER_TABLE}"
                        ).fetchone()["net"]
                        available = float(limits["initial_cash_sol"]) + float(flow) - float(limits["reserve_sol"])
                        if not quote_in / LAMPORTS_PER_SOL + fee_sol <= available + 1e-12:
                            con.rollback()
                            return PaperFill(status="NO_FILL", reason_codes=["MIN_SOL_RESERVE"], **base)
                    rows = con.execute(
                        f"SELECT mint,qty_raw,avg_entry_sol FROM {PAPER_POSITIONS_TABLE} "
                        "WHERE qty_raw != '0'").fetchall()
                    cost = sum(int(r["qty_raw"]) * float(r["avg_entry_sol"]) for r in rows)
                    if (len(rows) >= int(limits["max_open"]) or any(r["mint"] == mint for r in rows)
                            or not 0 <= cost + quote_in / LAMPORTS_PER_SOL <= float(limits["max_exposure_sol"]) + 1e-12):
                        con.rollback()
                        return PaperFill(status="NO_FILL", reason_codes=["PAPER_LIMIT_CHANGED"], **base)
                eff_qty = max(0, int(quote_out * (1.0 - haircut_frac)))
                if eff_qty <= 0:
                    con.rollback()
                    return PaperFill(status="NO_FILL", reason_codes=[R_NO_QUOTE], **base)
                sol_in = quote_in / LAMPORTS_PER_SOL
                slippage_cost_sol = sol_in * haircut_frac
                gross_pnl_sol = 0.0
                realized = -fee_sol  # haircut already reduced eff_qty and raised cost per token
                fee_usd = None
                _upsert_position(con, d.get("address"), mint, eff_qty,
                                 sol_in / eff_qty,
                                 realized, fee_sol, POSITION_OPEN, ts)
                sol_delta = -sol_in - fee_sol
            else:
                pos = _load_position(con, d.get("address"), mint)
                if pos is None or int(pos.get("qty_raw") or 0) <= 0:
                    con.rollback()
                    return PaperFill(status="NO_FILL", reason_codes=[R_NO_POSITION], **base)
                held = int(pos.get("qty_raw") or 0)
                if qty_raw > held:
                    con.rollback()
                    return PaperFill(status="NO_FILL", reason_codes=[R_INSUFFICIENT_QTY], **base)
                avg = float(pos.get("avg_entry_sol") or 0.0)
                sol_out_before_haircut = quote_out / LAMPORTS_PER_SOL
                sol_out_after = sol_out_before_haircut * (1.0 - haircut_frac)
                slippage_cost_sol = sol_out_before_haircut * haircut_frac
                eff_qty = -qty_raw
                gross_pnl_sol = sol_out_after - avg * qty_raw
                realized = gross_pnl_sol - fee_sol
                fee_usd = None
                remaining = held - qty_raw
                status = POSITION_CLOSED if remaining == 0 else POSITION_PARTIAL
                _upsert_position(con, d.get("address"), mint, eff_qty, avg,
                                 realized, fee_sol, status, ts)
                sol_delta = sol_out_after - fee_sol
            assumptions = {
                "detection_latency_sec": self.detection_latency_sec,
                "execution_latency_sec": self.execution_latency_sec,
                "slippage_haircut_bps": haircut,
                "fill_model": "FULL_QUOTE_FILL",
                "fees": fee_detail,
                "quote_age_ms": q.get("quote_age_ms"),
            }
            fill_id = str(uuid.uuid4())
            cost_sol = fee_sol + slippage_cost_sol
            con.execute(
                f"""INSERT INTO {PAPER_FILL_TABLE}
                    (fill_id, decision_id, event_id, signal_id, address, mint,
                     side, qty_raw, quote_id, input_mint, output_mint,
                     quote_amount_raw, quote_out_amount_raw,
                     slippage_haircut_bps, detection_latency_sec,
                     execution_latency_sec, fee_lamports, fee_usd,
                     slippage_cost_sol, cost_sol, gross_pnl_sol,
                     realized_pnl_sol, status, assumptions, provenance,
                     created_at)
                    VALUES ({", ".join("?" for _ in range(26))})""",
                (fill_id, d.get("decision_id"), d.get("event_id"),
                 d.get("signal_id"), d.get("address"), mint, side,
                 str(eff_qty), q.get("quote_id"), sizing.get("input_mint"),
                 sizing.get("output_mint"), str(quote_in), str(quote_out),
                 haircut, self.detection_latency_sec,
                 self.execution_latency_sec, fee_lamports, fee_usd,
                 slippage_cost_sol, cost_sol, gross_pnl_sol, realized,
                 FILL_STATUS_FILLED, json.dumps(assumptions, sort_keys=True,
                                                default=str),
                 FILL_PROVENANCE, ts),
            )
            con.execute(
                f"""INSERT INTO {PAPER_LEDGER_TABLE}
                    (entry_id, ts, fill_id, decision_id, event_id, address,
                     mint, action, qty_raw, sol_delta, fee_sol,
                     gross_pnl_sol, realized_pnl_sol, provenance, detail,
                     schema_version)
                    VALUES ({", ".join("?" for _ in range(16))})""",
                (str(uuid.uuid4()), ts, fill_id, d.get("decision_id"),
                 d.get("event_id"), d.get("address"), mint, side,
                 str(eff_qty), sol_delta, fee_sol, gross_pnl_sol, realized,
                 FILL_PROVENANCE,
                 json.dumps({"assumptions": assumptions,
                             "latency_sec": (self.detection_latency_sec
                                             + self.execution_latency_sec)},
                            sort_keys=True, default=str),
                 PAPER_SCHEMA_VERSION),
            )
            con.commit()
        except Exception as exc:  # noqa: BLE001 - fail closed, no partial fill
            try:
                con.rollback()
            except Exception:
                pass
            return PaperFill(status="NO_FILL",
                             reason_codes=[R_PERSIST_FAILED, type(exc).__name__],
                             **base)
        finally:
            con.close()
        out = {
            **base, "fill_id": fill_id, "mint": mint, "side": side,
            "qty_raw": str(eff_qty), "quote_id": q.get("quote_id"),
            "fee_lamports": fee_lamports, "fee_sol": fee_sol,
            "slippage_cost_sol": slippage_cost_sol, "cost_sol": cost_sol,
            "gross_pnl_sol": gross_pnl_sol, "realized_pnl_sol": realized,
            "status": FILL_STATUS_FILLED, "assumptions": assumptions,
            "provenance": FILL_PROVENANCE, "created_at": ts,
            "replay": False, "reason_codes": [R_FILLED],
        }
        return PaperFill(**out)

    def execute_decisions(self, decisions, context=None, quotes=None,
                          now=None) -> list[PaperFill]:
        """Execute each approved decision; rejections never produce fills."""
        ctx = dict(context or {})
        extra = dict(quotes or {})
        if extra:
            merged = dict(ctx.get("quotes") or {})
            merged.update(extra)
            ctx["quotes"] = merged
        out = []
        for d in decisions or []:
            out.append(self.execute(d, context=ctx, now=now))
        return out


class PaperPositionManager:
    """Read-only view over the durable Paper ledger/positions."""

    def __init__(self, db_path=DEFAULT_DB) -> None:
        self.db_path = db_path

    def missed_exits(self) -> list[dict]:
        """Sprzedaże portfeli bez papierowego wykonania, gdy pozycja nadal jest otwarta.

        Zwraca sygnały gotowe do ponowienia, od najstarszego. Liczą się tylko decyzje
        nowsze niż ostatnie kupno: starsze dotyczą poprzedniej, zamkniętej pozycji.
        """
        con = connect(self.db_path)
        try:
            _ensure_copy_tables(con)
            _ensure_paper_tables(con)
            rows = con.execute(
                f"""SELECT d.event_id, d.signal_id, d.address, d.token, d.reason_codes, d.input_snapshot
                    FROM {PAPER_POSITIONS_TABLE} p JOIN {COPY_DECISIONS_TABLE} d
                      ON d.address=p.address AND d.token=p.mint
                    WHERE p.qty_raw != '0' AND d.decision != ? AND d.input_snapshot IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM {PAPER_FILL_TABLE} f WHERE f.decision_id=d.decision_id)
                      AND d.created_at > (SELECT MAX(b.created_at) FROM {PAPER_FILL_TABLE} b
                          WHERE b.address=p.address AND b.mint=p.mint AND b.side='BUY')
                    ORDER BY d.created_at""", (DECISION_IGNORE,)).fetchall()
        finally:
            con.close()
        out = []
        for row in rows:
            snapshot = json.loads(row["input_snapshot"])
            # Bez pewnych danych o sprzedaży portfela ponowienie nic nie zmieni.
            hopeless = {REASON_DATA_UNAVAILABLE, REASON_FINALITY_UNKNOWN, REASON_NO_SIZING_DATA}
            if (snapshot.get("event_type") in (EVENT_SELL, EVENT_REDUCE, EVENT_CLOSE)
                    and not hopeless & set(json.loads(row["reason_codes"] or "[]"))):
                out.append({**snapshot, **{k: row[k] for k in ("event_id", "signal_id", "address", "token")}})
        return out

    def positions(self, address=None, include_closed=False, *, sizing_only=False) -> list[dict]:
        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            clauses, params = [], []
            if address:
                clauses.append("address=?")
                params.append(str(address))
            if not include_closed:
                clauses.append("qty_raw != '0'")
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            columns = "mint,qty_raw,avg_entry_sol" if sizing_only else "*"
            rows = con.execute(
                f"SELECT {columns} FROM {PAPER_POSITIONS_TABLE}{where} "
                "ORDER BY updated_at DESC", tuple(params)).fetchall()
            if sizing_only:
                return [dict(r) for r in rows]
            adjustments = {(r["address"], r["mint"]): r["adjustment"] for r in con.execute(
                f"SELECT address,mint,SUM(-fee_sol-realized_pnl_sol) AS adjustment "
                f"FROM {PAPER_LEDGER_TABLE} WHERE schema_version=1 AND action='BUY' "
                "GROUP BY address,mint")}
            positions = [dict(r) for r in rows]
            for pos in positions:
                adj = adjustments.get((pos["address"], pos["mint"]), 0)
                pos["legacy_adjustment_sol"] = adj
                pos["realized_pnl_sol"] += adj
            return positions
        finally:
            con.close()

    def fills(self, address=None, limit=100) -> list[dict]:
        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            if address:
                rows = con.execute(
                    f"SELECT * FROM {PAPER_FILL_TABLE} WHERE address=? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (str(address), int(limit))).fetchall()
            else:
                rows = con.execute(
                    f"SELECT * FROM {PAPER_FILL_TABLE} "
                    "ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def ledger(self, limit=100) -> list[dict]:
        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            rows = con.execute(
                f"SELECT * FROM {PAPER_LEDGER_TABLE} "
                "ORDER BY ts DESC LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def summary(self) -> dict:
        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            # Legacy BUY rows expensed the haircut twice. Preserve the journal
            # and expose the difference explicitly when reading older fills.
            totals = con.execute(
                f"""SELECT COUNT(*) AS n, COALESCE(SUM(realized_pnl_sol),0) AS recorded,
                    COALESCE(SUM(fee_sol),0) AS fees,
                    COALESCE(SUM(CASE WHEN action='BUY' AND schema_version=1
                        THEN -fee_sol-realized_pnl_sol ELSE 0 END),0) AS adjustment
                    FROM {PAPER_LEDGER_TABLE}""").fetchone()
            open_n = con.execute(
                f"SELECT COUNT(*) AS n FROM {PAPER_POSITIONS_TABLE} "
                "WHERE qty_raw != '0'").fetchone()["n"]
            return {
                "provenance": FILL_PROVENANCE,
                "fill_count": totals["n"],
                "legacy_adjustment_sol": totals["adjustment"],
                "open_positions": int(open_n),
                "realized_net_pnl_sol": totals["recorded"] + totals["adjustment"],
                "fees_sol": totals["fees"],
            }
        finally:
            con.close()

    def mark_exit_blocked(self, address: str, mint: str,
                          reason: str = "EXIT_QUOTE_UNAVAILABLE") -> bool:
        """Flag an existing position when an exit quote is unavailable."""
        con = connect(self.db_path)
        try:
            _ensure_paper_tables(con)
            cur = con.execute(
                f"UPDATE {PAPER_POSITIONS_TABLE} SET status=?, updated_at=? "
                "WHERE address=? AND mint=? AND qty_raw != '0'",
                (POSITION_EXIT_BLOCKED, time.time(), str(address), str(mint)))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()


__all__ = [
    "PAPER_SCHEMA_VERSION", "FILL_STATUS_FILLED", "FILL_PROVENANCE",
    "POSITION_OPEN", "POSITION_PARTIAL", "POSITION_CLOSED",
    "POSITION_EXIT_BLOCKED", "PaperFill", "PaperExecutionAdapter",
    "PaperPositionManager", "DEFAULT_MAX_QUOTE_AGE_SEC",
]
