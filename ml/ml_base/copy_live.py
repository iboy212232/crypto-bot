"""Copy Trading LIVE adapter — contract and state machine only.

This module is intentionally WITHOUT a working signer.  Real signing is
`BLOCKED_PENDING_KEY_MANAGEMENT`: no private key, seed phrase, API key,
transaction broadcast or remote execute call is implemented here. Tests use
injectable mocks exclusively.  PAPER execution lives in ``copy_paper`` and is
the only execution adapter enabled by default.
"""

import hashlib
import json
import time
import uuid
from typing import Optional

from .store import connect, DEFAULT_DB

LIVE_SCHEMA_VERSION = 1

LIVE_INTENTS_TABLE = "copy_live_intents"
LIVE_ORDERS_TABLE = "copy_live_orders"
LIVE_ATTEMPTS_TABLE = "copy_live_execution_attempts"
LIVE_RECON_TABLE = "copy_live_reconciliations"
LIVE_FILLS_TABLE = "copy_live_fills"
LIVE_STATE_TABLE = "copy_live_module_state"

KEY_STATUS_BLOCKED = "BLOCKED_PENDING_KEY_MANAGEMENT"
MODE_LIVE_DISABLED = "LIVE_DISABLED"
MODE_LIVE_ARMED = "LIVE_ARMED"
PROVENANCE_LIVE_PENDING = "LIVE_PENDING"
PROVENANCE_LIVE_CONFIRMED = "LIVE_CONFIRMED"

S_PROPOSED = "PROPOSED"
S_RISK_APPROVED = "RISK_APPROVED"
S_QUOTED = "QUOTED"
S_SUBMITTED = "SUBMITTED"
S_CONFIRMED = "CONFIRMED"
S_FINALIZED = "FINALIZED"
S_FAILED = "FAILED"
S_EXPIRED = "EXPIRED"
S_UNKNOWN = "UNKNOWN"
S_RECON_REQUIRED = "RECONCILIATION_REQUIRED"
S_BLOCKED = "BLOCKED"

R_DISABLED = "LIVE_DISABLED"
R_NO_SIGNER = "NO_APPROVED_SIGNER"
R_NOT_APPROVED = "RISK_NOT_APPROVED"
R_MODE = "MODE_MISMATCH"
R_NO_QUOTE = "NO_QUOTE"
R_STALE_QUOTE = "STALE_QUOTE"
R_QUOTE_MISMATCH = "QUOTE_MISMATCH"
R_VALIDATION = "ORDER_VALIDATION_FAILED"
R_IDEMPOTENT = "DUPLICATE_INTENT_BLOCKED"
R_KILL_SWITCH = "KILL_SWITCH_ACTIVE"
R_UNCONFIRMED = "UNCONFIRMED_TRANSACTION"
R_RECON_REQUIRED = "RECONCILIATION_REQUIRED"
R_MISMATCH = "FILL_MISMATCH"
R_REPLAY = "REPLAY_EXISTING_ORDER"

COPYABLE_DECISIONS = frozenset(("COPY_BUY", "COPY_SELL", "COPY_PARTIAL_SELL"))


class LiveBlocked(RuntimeError):
    """Raised whenever Live execution is not explicitly authorised."""


class BlockedSigner:
    """Signer interface placeholder. Refuses every payload, always."""

    status = KEY_STATUS_BLOCKED

    def sign(self, order: dict, intent: dict) -> dict:  # pragma: no cover - never called in tests
        raise LiveBlocked(KEY_STATUS_BLOCKED)


class MockSigner:
    """Offline test double only. Never reads a real key and never signs bytes."""

    def __init__(self, signature="mock-signature"):
        self.signature = signature
        self.calls = []

    def sign(self, order: dict, intent: dict) -> dict:
        self.calls.append({"order": order, "intent_id": intent.get("intent_id")})
        return {"signature": self.signature, "mock": True}


class MockOrderProvider:
    """Offline stand-in for a future risk-approved Jupiter /order with taker."""

    def __init__(self, order=None):
        self.order = order or {"transaction": "mock-transaction", "requestId": "mock-request"}
        self.calls = []

    def get_order(self, sizing: dict, intent: dict) -> dict:
        self.calls.append(dict(sizing))
        return dict(self.order)


class MockSubmitter:
    """Offline stand-in for a future Jupiter execute call, no HTTP."""

    def __init__(self, result=None):
        self.result = result or {"status": "Success", "code": 0,
                                 "signature": "mock-signature",
                                 "confirmed": True}
        self.calls = []

    def submit(self, signed: dict, intent: dict) -> dict:
        self.calls.append({"signed": signed, "intent_id": intent.get("intent_id")})
        return dict(self.result)


class LiveResult(dict):
    def __init__(self, **fields):
        super().__init__()
        self.update(fields)
        self.__dict__.update(self)

    def __getattr__(self, name):
        if name in self:
            return self[name]
        raise AttributeError(name)

    def to_dict(self):
        return dict(self)


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _begin_write(con):
    backend = str(getattr(con, "backend", "sqlite") or "sqlite").lower()
    stmt = "BEGIN" if "postgres" in backend else "BEGIN IMMEDIATE"
    try:
        con.execute(stmt)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if ("cannot start a transaction within a transaction" not in msg
                and "transaction is active" not in msg
                and "there is already a transaction in progress" not in msg):
            raise


def _ensure_live_tables(con):
    """Additive schema creation. Call before opening a write transaction."""
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {LIVE_INTENTS_TABLE} (
        intent_id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        decision_id TEXT,
        event_id TEXT,
        signal_id TEXT,
        address TEXT,
        mint TEXT,
        side TEXT,
        amount_raw TEXT,
        mode TEXT,
        risk_approved INTEGER,
        status TEXT NOT NULL,
        reason_codes TEXT,
        created_at REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_live_intents_event ON {LIVE_INTENTS_TABLE}(event_id);

    CREATE TABLE IF NOT EXISTS {LIVE_ORDERS_TABLE} (
        order_id TEXT PRIMARY KEY,
        intent_id TEXT NOT NULL UNIQUE,
        input_mint TEXT,
        output_mint TEXT,
        amount_raw TEXT,
        out_amount_raw TEXT,
        request_id TEXT,
        route TEXT,
        quote_id TEXT,
        status TEXT NOT NULL,
        signature TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS {LIVE_ATTEMPTS_TABLE} (
        attempt_id TEXT PRIMARY KEY,
        intent_id TEXT NOT NULL,
        order_id TEXT,
        status TEXT NOT NULL,
        reason_codes TEXT,
        signature TEXT,
        detail TEXT,
        created_at REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_live_attempts_intent ON {LIVE_ATTEMPTS_TABLE}(intent_id);

    CREATE TABLE IF NOT EXISTS {LIVE_RECON_TABLE} (
        recon_id TEXT PRIMARY KEY,
        intent_id TEXT NOT NULL,
        signature TEXT,
        expected_qty_raw TEXT,
        actual_qty_raw TEXT,
        balance_before TEXT,
        balance_after TEXT,
        status TEXT NOT NULL,
        reason_codes TEXT,
        detail TEXT,
        created_at REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS {LIVE_FILLS_TABLE} (
        fill_id TEXT PRIMARY KEY,
        intent_id TEXT NOT NULL UNIQUE,
        event_id TEXT,
        decision_id TEXT,
        address TEXT,
        mint TEXT,
        side TEXT,
        qty_raw TEXT,
        signature TEXT,
        fee_lamports REAL,
        realized_pnl_sol REAL,
        status TEXT NOT NULL,
        provenance TEXT NOT NULL,
        detail TEXT,
        created_at REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS {LIVE_STATE_TABLE} (
        state_key TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        reason TEXT,
        actor TEXT,
        updated_at REAL NOT NULL
    );
    """)


def _reasons(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(list(value), default=str)
    except (TypeError, ValueError):
        return str(value)


def intent_idempotency_key(decision: dict) -> str:
    """Stable key: one intent per event, even after restart/redelivery."""
    event_id = _get(decision, "event_id") or _get(decision, "signal_id")
    decision_id = _get(decision, "decision_id")
    payload = json.dumps([str(event_id), str(decision_id)], sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def quote_is_valid_for_live(quote, sizing: dict, max_age_sec: float) -> tuple:
    """Fail-closed validation of a risk-approved, fresh, exact quote."""
    if quote is None:
        return False, [R_NO_QUOTE]
    reasons = []
    if _get(quote, "status") != "OK" or not _get(quote, "acceptable", False):
        reasons.append("QUOTE_NOT_ACCEPTABLE")
    if _get(quote, "signable", False) or _get(quote, "taker_sent", False):
        reasons.append("QUOTE_MUST_NOT_CONTAIN_TAKER")
    try:
        age_ms = float(_get(quote, "quote_age_ms", 0) or 0)
    except (TypeError, ValueError):
        return False, [R_STALE_QUOTE]
    if age_ms > float(max_age_sec) * 1000.0:
        reasons.append(R_STALE_QUOTE)
    if str(_get(quote, "input_mint")) != str(sizing.get("input_mint")):
        reasons.append(R_QUOTE_MISMATCH)
    if str(_get(quote, "output_mint")) != str(sizing.get("output_mint")):
        reasons.append(R_QUOTE_MISMATCH)
    if str(_get(quote, "amount_raw")) != str(sizing.get("amount_raw")):
        reasons.append(R_QUOTE_MISMATCH)
    try:
        impact = float(_get(quote, "price_impact_pct", 0) or 0)
    except (TypeError, ValueError):
        return False, [R_VALIDATION]
    if impact < 0:
        reasons.append(R_VALIDATION)
    return (not reasons), reasons


class LiveKillSwitch:
    """Persistent, backend-only kill switch for new Live entries."""

    KEY = "live_entries"

    def __init__(self, db_path=DEFAULT_DB):
        self.db_path = db_path

    def is_active(self) -> bool:
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            row = con.execute(
                f"SELECT status FROM {LIVE_STATE_TABLE} WHERE state_key=?",
                (self.KEY,)).fetchone()
        finally:
            con.close()
        return bool(row and str(row[0]).upper() in ("STOP", "BLOCKED", "DISABLED"))

    def activate(self, reason: str, actor: str = "risk_engine", now=None) -> None:
        now = time.time() if now is None else float(now)
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            con.execute(
                f"""INSERT INTO {LIVE_STATE_TABLE} (state_key,status,reason,actor,updated_at)
                    VALUES (?,?,?,?,?)
                    ON CONFLICT(state_key) DO UPDATE SET
                      status=excluded.status, reason=excluded.reason,
                      actor=excluded.actor, updated_at=excluded.updated_at""",
                (self.KEY, "STOP", str(reason), str(actor), now))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def clear(self, reason: str, actor: str = "manual", now=None) -> None:
        """Deliberately explicit: GUI/ML have no route to this method."""
        now = time.time() if now is None else float(now)
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            con.execute(
                f"UPDATE {LIVE_STATE_TABLE} SET status='OK', reason=?, actor=?, updated_at=? "
                f"WHERE state_key=?", (str(reason), str(actor), now, self.KEY))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()


class LiveExecutionAdapter:
    """Complete Live contract with blocked signing — NO real execution.

    ``enabled`` must be explicitly True AND a non-default signer/order provider
    and submitter must be injected.  By default every call returns a BLOCKED
    result and persists an audit trail; nothing is signed or broadcast.
    """

    def __init__(self, db_path=DEFAULT_DB, enabled: bool = False,
                 signer=None, order_provider=None, submitter=None,
                 max_quote_age_sec: float = 10.0,
                 max_price_impact_pct: float = 10.0,
                 kill_switch=None):
        self.db_path = db_path
        self.enabled = bool(enabled)
        self.signer = signer or BlockedSigner()
        self.order_provider = order_provider
        self.submitter = submitter
        self.max_quote_age_sec = float(max_quote_age_sec)
        self.max_price_impact_pct = float(max_price_impact_pct)
        self.kill_switch = kill_switch or LiveKillSwitch(db_path=db_path)

    def health(self) -> dict:
        reasons = []
        if not self.enabled:
            reasons.append(R_DISABLED)
        if isinstance(self.signer, BlockedSigner):
            reasons.append(R_NO_SIGNER)
        if self.order_provider is None:
            reasons.append("NO_ORDER_PROVIDER")
        if self.submitter is None:
            reasons.append("NO_SUBMITTER")
        if self.kill_switch.is_active():
            reasons.append(R_KILL_SWITCH)
        return {"live_ready": not reasons, "reasons": reasons,
                "key_status": getattr(self.signer, "status", "UNKNOWN"),
                "schema_version": LIVE_SCHEMA_VERSION}

    def _blocked(self, intent_id, reasons, status=S_BLOCKED) -> LiveResult:
        return LiveResult(intent_id=intent_id, status=status, approved=False,
                          signed=False, submitted=False, signature=None,
                          reason_codes=list(reasons), provenance=PROVENANCE_LIVE_PENDING)

    def _persist_intent(self, decision: dict, ikey: str, status: str,
                        reasons, now: float) -> str:
        iid = intent_idempotency_key(decision)
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            row = con.execute(
                f"SELECT intent_id,status FROM {LIVE_INTENTS_TABLE} WHERE idempotency_key=?",
                (ikey,)).fetchone()
            if row is not None:
                return str(row[0])
            con.execute(
                f"""INSERT INTO {LIVE_INTENTS_TABLE}
                    (intent_id,idempotency_key,decision_id,event_id,signal_id,address,
                     mint,side,amount_raw,mode,risk_approved,status,reason_codes,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, ikey, _get(decision, "decision_id"), _get(decision, "event_id"),
                 _get(decision, "signal_id"), _get(decision, "address"),
                 _get(decision, "token"), _get(decision, "decision"),
                 str(_get(decision, "amount_raw")), _get(decision, "mode", MODE_LIVE_DISABLED),
                 1 if _get(decision, "risk_approved") else 0, status,
                 _reasons(reasons), now))
            con.commit()
            return iid
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _intent_status(self, iid: str) -> Optional[str]:
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            row = con.execute(
                f"SELECT status FROM {LIVE_INTENTS_TABLE} WHERE intent_id=?", (iid,)
            ).fetchone()
            return str(row[0]) if row else None
        finally:
            con.close()

    def _record_attempt(self, iid, oid, status, reasons, signature=None, detail=None, now=None):
        now = time.time() if now is None else float(now)
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            con.execute(
                f"""INSERT INTO {LIVE_ATTEMPTS_TABLE}
                    (attempt_id,intent_id,order_id,status,reason_codes,signature,detail,created_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), iid, oid, str(status), _reasons(reasons), signature,
                 None if detail is None else json.dumps(detail, default=str), now))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def prepare_intent(self, decision: dict, quote=None, now=None) -> LiveResult:
        """Validate and persist an intent. Never signs or submits."""
        now = time.time() if now is None else float(now)
        ikey = intent_idempotency_key(decision)
        iid = intent_idempotency_key(decision)
        existing = self._intent_status(iid)
        if existing is not None:
            return LiveResult(intent_id=iid, status=S_BLOCKED, approved=False,
                              signed=False, submitted=False,
                              reason_codes=[R_IDEMPOTENT], existing_status=existing)
        reasons = []
        if not self.enabled:
            reasons.append(R_DISABLED)
        if self.kill_switch.is_active():
            reasons.append(R_KILL_SWITCH)
        if _get(decision, "decision") not in COPYABLE_DECISIONS:
            reasons.append(R_VALIDATION)
        if not _get(decision, "risk_approved"):
            reasons.append(R_NOT_APPROVED)
        if _get(decision, "mode") not in (MODE_LIVE_ARMED, "live"):
            reasons.append(R_MODE)
        sizing = _get(decision, "sizing") or {}
        if not sizing:
            reasons.append(R_VALIDATION)
        else:
            ok, qreasons = quote_is_valid_for_live(
                quote or _get(decision, "quote"), sizing, self.max_quote_age_sec)
            reasons.extend(qreasons)
            try:
                impact = float(_get(quote, "price_impact_pct", 0) or 0)
                if impact > self.max_price_impact_pct:
                    reasons.append("PRICE_IMPACT_TOO_HIGH")
            except (TypeError, ValueError):
                reasons.append(R_VALIDATION)
        status = S_RISK_APPROVED if not reasons else S_BLOCKED
        self._persist_intent(decision, ikey, status, reasons, now)
        return LiveResult(intent_id=iid, approved=not reasons, status=status,
                          signed=False, submitted=False, reason_codes=reasons,
                          quote_valid=not reasons)

    def execute(self, decision: dict, quote=None, context=None, now=None) -> LiveResult:
        """Full Live state machine — mocks only, hard-blocked by default."""
        now = time.time() if now is None else float(now)
        prepared = self.prepare_intent(decision, quote=quote, now=now)
        iid = prepared.get("intent_id")
        if not prepared.get("approved"):
            return prepared
        health = self.health()
        if not health["live_ready"] or isinstance(self.signer, BlockedSigner):
            reasons = health["reasons"] or [R_NO_SIGNER]
            self._record_attempt(iid, None, S_BLOCKED, reasons, now=now)
            return self._blocked(iid, reasons)
        sizing = _get(decision, "sizing") or {}
        try:
            order = self.order_provider.get_order(sizing, {"intent_id": iid})
            if not order or not order.get("transaction") or not order.get("requestId"):
                raise LiveBlocked("incomplete order")
        except Exception:
            reasons = [R_VALIDATION]
            self._record_attempt(iid, None, S_BLOCKED, reasons, now=now)
            return self._blocked(iid, reasons)
        oid = str(uuid.uuid4())
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            con.execute(
                f"""UPDATE {LIVE_INTENTS_TABLE} SET status=?, reason_codes=NULL
                    WHERE intent_id=?""", (S_QUOTED, iid))
            con.execute(
                f"""INSERT INTO {LIVE_ORDERS_TABLE}
                    (order_id,intent_id,input_mint,output_mint,amount_raw,out_amount_raw,
                     request_id,route,quote_id,status,signature,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (oid, iid, sizing.get("input_mint"), sizing.get("output_mint"),
                 str(sizing.get("amount_raw")),
                 str(_get(quote or _get(decision, "quote"), "out_amount_raw")),
                 str(order.get("requestId")),
                 None if _get(quote or _get(decision, "quote"), "route") is None
                 else json.dumps(_get(quote or _get(decision, "quote"), "route"), default=str),
                 _get(quote or _get(decision, "quote"), "quote_id"), S_QUOTED, None, now, now))
            con.execute(
                f"UPDATE {LIVE_INTENTS_TABLE} SET status=? WHERE intent_id=?",
                (S_QUOTED, iid))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        try:
            signed = self.signer.sign(order, {"intent_id": iid, "sizing": sizing})
            signature = str(signed.get("signature") or "")
            if not signature:
                raise LiveBlocked("signer returned no signature")
        except Exception:
            reasons = [R_NO_SIGNER]
            self._record_attempt(iid, oid, S_BLOCKED, reasons, now=now)
            return self._blocked(iid, reasons)
        self._record_attempt(iid, oid, S_SUBMITTED, [], signature=signature,
                             detail={"request_id": order.get("requestId")}, now=now)
        con = connect(self.db_path)
        try:
            _begin_write(con)
            con.execute(
                f"UPDATE {LIVE_ORDERS_TABLE} SET status=?,signature=?,updated_at=? WHERE order_id=?",
                (S_SUBMITTED, signature, now, oid))
            con.execute(
                f"UPDATE {LIVE_INTENTS_TABLE} SET status=? WHERE intent_id=?",
                (S_SUBMITTED, iid))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        try:
            result = self.submitter.submit(signed, {"intent_id": iid})
        except Exception:
            # Timeout is ambiguous: never retry, require reconciliation.
            self._record_attempt(iid, oid, S_UNKNOWN, [R_RECON_REQUIRED],
                                 signature=signature, now=now)
            self._set_intent_status(iid, S_RECON_REQUIRED)
            return self._blocked(iid, [R_RECON_REQUIRED], status=S_RECON_REQUIRED)
        confirmed = bool(result.get("confirmed", result.get("status") == "Success"))
        if not confirmed:
            self._record_attempt(iid, oid, S_FAILED, [R_UNCONFIRMED],
                                 signature=signature, now=now)
            self._set_intent_status(iid, S_FAILED)
            return self._blocked(iid, [R_UNCONFIRMED], status=S_FAILED)
        self._record_attempt(iid, oid, S_CONFIRMED, [], signature=signature, now=now)
        self._set_intent_status(iid, S_CONFIRMED)
        self._persist_live_fill(decision, iid, oid, signature, sizing, result, now)
        return LiveResult(intent_id=iid, order_id=oid, status=S_CONFIRMED,
                          approved=True, signed=True, submitted=True,
                          signature=signature, actual_qty_raw=str(result.get("out_amount_raw")
                                                                  or sizing.get("amount_raw")),
                          reason_codes=[], provenance=PROVENANCE_LIVE_PENDING)

    def _set_intent_status(self, iid, status):
        con = connect(self.db_path)
        try:
            _begin_write(con)
            con.execute(
                f"UPDATE {LIVE_INTENTS_TABLE} SET status=? WHERE intent_id=?", (status, iid))
            con.execute(
                f"UPDATE {LIVE_ORDERS_TABLE} SET status=?,updated_at=? WHERE intent_id=?",
                (status, time.time(), iid))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _persist_live_fill(self, decision, iid, oid, signature, sizing, result, now):
        con = connect(self.db_path)
        try:
            _begin_write(con)
            con.execute(
                f"""INSERT OR IGNORE INTO {LIVE_FILLS_TABLE}
                    (fill_id,intent_id,event_id,decision_id,address,mint,side,qty_raw,
                     signature,fee_lamports,realized_pnl_sol,status,provenance,detail,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), iid, _get(decision, "event_id"),
                 _get(decision, "decision_id"), _get(decision, "address"),
                 _get(decision, "token"), _get(decision, "decision"),
                 str(result.get("out_amount_raw") or sizing.get("amount_raw")),
                 signature, float(result.get("fee_lamports") or 0),
                 float(result.get("realized_pnl_sol") or 0), S_CONFIRMED,
                 PROVENANCE_LIVE_CONFIRMED,
                 json.dumps({"request_id": result.get("requestId"), "mock": True}, default=str),
                 now))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def reconcile(self, intent_id: str, balance_before, balance_after,
                  expected_qty_raw=None, status=None, now=None) -> LiveResult:
        """Compare expected order against observed balance delta. Fail-closed."""
        now = time.time() if now is None else float(now)
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            row = con.execute(
                f"SELECT signature FROM {LIVE_ORDERS_TABLE} WHERE intent_id=?",
                (intent_id,)).fetchone()
        finally:
            con.close()
        signature = str(row[0]) if row and row[0] else None
        try:
            before, after = int(balance_before), int(balance_after)
        except (TypeError, ValueError):
            status, reasons = S_UNKNOWN, [R_RECON_REQUIRED]
        else:
            actual = after - before
            expected = int(expected_qty_raw) if expected_qty_raw is not None else None
            if expected is None or actual <= 0 or (expected and abs(actual - expected) > max(1, expected // 1000)):
                status, reasons = S_RECON_REQUIRED, [R_MISMATCH]
            else:
                status, reasons = S_FINALIZED, []
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            _begin_write(con)
            con.execute(
                f"""INSERT INTO {LIVE_RECON_TABLE}
                    (recon_id,intent_id,signature,expected_qty_raw,actual_qty_raw,
                     balance_before,balance_after,status,reason_codes,detail,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), intent_id, signature,
                 None if expected_qty_raw is None else str(expected_qty_raw),
                 str(after - before) if str(status) != S_UNKNOWN else None,
                 str(balance_before), str(balance_after), str(status),
                 _reasons(reasons), None, now))
            con.execute(
                f"UPDATE {LIVE_INTENTS_TABLE} SET status=? WHERE intent_id=?",
                (status or str(status), intent_id))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return LiveResult(intent_id=intent_id, status=status or str(status),
                          signature=signature, reason_codes=list(reasons),
                          approved=False, signed=False, submitted=False)

    def list_orders(self, limit=100):
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            rows = con.execute(
                f"SELECT * FROM {LIVE_ORDERS_TABLE} ORDER BY created_at DESC LIMIT ?",
                (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def list_reconciliations(self, limit=100):
        con = connect(self.db_path)
        try:
            _ensure_live_tables(con)
            rows = con.execute(
                f"SELECT * FROM {LIVE_RECON_TABLE} ORDER BY created_at DESC LIMIT ?",
                (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()


__all__ = [
    "LIVE_SCHEMA_VERSION", "KEY_STATUS_BLOCKED", "MODE_LIVE_DISABLED", "MODE_LIVE_ARMED",
    "S_PROPOSED", "S_RISK_APPROVED", "S_QUOTED", "S_SUBMITTED", "S_CONFIRMED",
    "S_FINALIZED", "S_FAILED", "S_EXPIRED", "S_UNKNOWN", "S_RECON_REQUIRED", "S_BLOCKED",
    "LiveBlocked", "BlockedSigner", "MockSigner", "MockOrderProvider", "MockSubmitter",
    "LiveResult", "LiveKillSwitch", "LiveExecutionAdapter", "intent_idempotency_key",
    "quote_is_valid_for_live",
]
