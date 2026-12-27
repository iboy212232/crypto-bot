"""
A memecoin bot for DEXes (Solana), PAPER / QUOTE / LIVE mode.

Problem: new tokens live for hours and have no history, so it is not possible to
choose a strategy by backtesting on the data of a given token.
Solution: we choose the strategy at the level of ALL tokens.
 1. Scans new pools (GeckoTerminal) and watches them every few dozen seconds.
 2. Hard safety filters (mint/freeze authorities, Token-2022 extensions,
    RugCheck, liquidity, presence of sells = anti-honeypot).
 3. A few "arms" strategy (entry + exit) runs in parallel on paper,
    with a slippage model that depends on liquidity.
 4. Every 10 min a report: which arm actually earns on the latest trades.
    "Champion" appears only after MIN_N trades and a positive average.

LIVE_MODE modes:
  quote - paper + real Jupiter quotes and an anti-honeypot test, no wallet (default)
  live  - real transactions (requires LIVE_CONFIRM=YES and a wallet)

Real positions are watched in a separate, fast thread (LIVE_TICK_SEC),
on real Jupiter quotes, not on GeckoTerminal prices. Entries still
is set by the paper model (TICK_SEC), so the bot is not a sniper.

Data: GeckoTerminal, RugCheck, public Solana RPC.
Run:  python dex_bot.py
"""


# Table of contents (sections):
# 1. Configuration and thresholds (env, ARMS)
# 2. Data sources (GeckoTerminal, DexScreener, RugCheck)
# 3. Engine - state and persistence (_load, _save)
# 4. Engine - scan and tick (scan, tick, done_pools)
# 5. Engine - entries (_entries, entry_signal, cheap_ok)
# 6. Engine - paper exits (_manage, _close_position)
# 7. Engine - real LIVE transactions (_live_buy, _live_sell, _manage_live, live_tick)
# 8. Engine - limits and halt (_enforce_limits, _hard_limit_breached, _live_risk_ok)
# 9. Engine - champion, report, statistics (_arm_stats)
# 10. Signal copying (copy_tick)
import os, sys, json, csv, time, logging, statistics, random, threading, traceback, uuid
import faulthandler
from collections import deque
from contextlib import contextmanager
import datetime as dt
from math import isfinite
from concurrent.futures import ThreadPoolExecutor
import requests

import live_gate
import live_stage
import shadow
import paper_wallet
import price_trail
import trade_retention
import helius_webhook
import wallet_discovery
import token_intel
import gmgn
from ml.ml_base.trade_repository import (
    LedgerError, PositionOpen, SqliteTradeRepository, TradeClosed, ExecutionIntent,
    ExecutionResult, default_ledger_path, initialize_ledger, new_position_id)

import envfile
envfile.load()
# from before the dashboard overrides: the reference point for refresh_strategy_switches
_ENV_ADAPTIVE_MODE = os.getenv("PAPER_ADAPTIVE_MODE", "true")
_ENV_DISABLED_ARMS = os.getenv("PAPER_DISABLED_ARMS", "")

try:
    import settings_admin
    settings_admin.apply_to_environ()   # before reading the constants below and in ai_advisor
except Exception:
    pass

PHONE = os.getenv("CRYPTOBOT_ANDROID") == "1"
mobile_notify = None


def _notify(event, key, title, body):
    """ntfy: only the queue in the database, no network; a notification error does not touch trading."""
    try:
        if PHONE:
            if mobile_notify is not None:
                import android_entry
                mobile_notify(event, key, android_entry.redact(str(title)), android_entry.redact(str(body)))
            return
        from settings_admin import notify
        notify.emit(event, key, title, body)
    except Exception as e:
        log.debug(f"notify: {e}")


try:
    import ai_advisor
except Exception:  # the advisor is optional, its absence must not crash the bot
    ai_advisor = None

try:
    import x_verify
except Exception:
    x_verify = None

try:
    import memory
except Exception:  # memory is optional, its absence must not crash the bot
    memory = None

try:  # scanner events are optional and can never stop the scan
    from ml.ml_base import scan_events as scan_events
    _HAVE_SCAN_EVENTS = True
except Exception:
    scan_events = None
    _HAVE_SCAN_EVENTS = False

# ---------- Konfiguracja ----------
GT = "https://api.geckoterminal.com/api/v2"
# DexScreener (free, no key) - a fallback source for quotes and discovery when GeckoTerminal fails (429/outage).
DS = "https://api.dexscreener.com/latest/dex/pairs/solana"
DS_BOOSTS = "https://api.dexscreener.com/token-boosts/latest/v1"
DS_API_KEY = os.getenv("DEXSCREENER_API_KEY", "").strip()
RPC = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
try:
    from rpc_manager import RpcManager as _RpcManager
    RPC_MANAGER = _RpcManager.from_env()
except Exception:  # pragma: no cover - manager is optional
    RPC_MANAGER = None
RUGCHECK_API_KEY = os.getenv("RUGCHECK_API_KEY", "").strip()
REQUIRE_RUGCHECK = os.getenv("REQUIRE_RUGCHECK", "true").lower() != "false"
# off | shadow (logs the proposal) | active (PAPER: size multiplier; never in live). ML_LEARNER_SHADOW=true = old shadow alias.
ML_LEARNER_MODE = os.getenv("ML_LEARNER_MODE", "").strip().lower() or (
    "shadow" if os.getenv("ML_LEARNER_SHADOW", "false").strip().lower() in ("1", "true", "yes", "on") else "off")
if ML_LEARNER_MODE not in ("off", "shadow", "active"):
    ML_LEARNER_MODE = "off"
ML_LEARNER_SHADOW = ML_LEARNER_MODE != "off"
ML_LEARNER_VETO = os.getenv("ML_LEARNER_VETO", "false").strip().lower() in ("1", "true", "yes", "on")
ML_LEARNER_RETRAIN_SEC = float(os.getenv("ML_LEARNER_RETRAIN_SEC", "21600"))
PAPER_ADAPTIVE_MODE = os.getenv("PAPER_ADAPTIVE_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
PAPER_ADAPTIVE_ALLOCATION = os.getenv("PAPER_ADAPTIVE_ALLOCATION", "true").strip().lower() in ("1", "true", "yes", "on")
PAPER_ADAPTIVE_WAIT = os.getenv("PAPER_ADAPTIVE_WAIT", "true").strip().lower() in ("1", "true", "yes", "on")
PAPER_ADAPTIVE_MAX_ARMS = os.getenv("PAPER_ADAPTIVE_MAX_ARMS", "").strip()
# Arms disabled from new entries (comma-separated), e.g. PAPER_DISABLED_ARMS=dip_after_pump; open positions run to the end.
PAPER_DISABLED_ARMS = {a.strip() for a in os.getenv("PAPER_DISABLED_ARMS", "").split(",") if a.strip()}
_STARTUP_ADAPTIVE_MODE = _ENV_ADAPTIVE_MODE.strip().lower() in ("1", "true", "yes", "on")
_STARTUP_DISABLED_ARMS = {a.strip() for a in _ENV_DISABLED_ARMS.split(",") if a.strip()}


def _reset_live_switches():
    """In LIVE the starting point is .env: a failed dashboard read must not leave loosened values."""
    global PAPER_ADAPTIVE_MODE, PAPER_DISABLED_ARMS
    if LIVE_MODE == "live":
        PAPER_ADAPTIVE_MODE, PAPER_DISABLED_ARMS = _STARTUP_ADAPTIVE_MODE, _STARTUP_DISABLED_ARMS


def refresh_strategy_switches():
    """Strategy switches from the dashboard, read on the fly. In LIVE the dashboard can only disable arms."""
    global PAPER_ADAPTIVE_MODE, PAPER_DISABLED_ARMS
    if PHONE and LIVE_MODE == "quote":
        # The Android form persists to .env and updates this process after a successful write.
        PAPER_ADAPTIVE_MODE = os.getenv("PAPER_ADAPTIVE_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
        PAPER_DISABLED_ARMS = {a.strip() for a in os.getenv("PAPER_DISABLED_ARMS", "").split(",") if a.strip()}
        return
    try:
        if not settings_admin.settings_path().is_file():
            return
        stored = settings_admin.export()
    except Exception:
        return                      # the last known values stay
    disabled = stored.get("PAPER_DISABLED_ARMS")
    disabled = (_STARTUP_DISABLED_ARMS if disabled is None
                else {a for a in disabled.split(",") if a})
    mode = stored.get("PAPER_ADAPTIVE_MODE")
    mode = _STARTUP_ADAPTIVE_MODE if mode is None else mode == "true"
    if LIVE_MODE == "live":
        disabled, mode = disabled | _STARTUP_DISABLED_ARMS, _STARTUP_ADAPTIVE_MODE
    PAPER_ADAPTIVE_MODE, PAPER_DISABLED_ARMS = mode, disabled


PAPER_MIN_LIQUIDITY_USD = float(os.getenv("PAPER_MIN_LIQUIDITY_USD", "0"))
# Paper position size multiplier for mints without a suffix "pump" (not from pump.fun); 1 = unchanged, 0 = do not enter.
# Paper backtest (1442 tx): PF 0.36 vs 0.72, difference E +3,1 $ (CI 1.6..4.6), but over the last 40% of the time the CI includes 0.
PAPER_NONPUMP_SIZE_MULT = max(0.0, float(os.getenv("PAPER_NONPUMP_SIZE_MULT", "1")))
PAPER_SINGLE_PER_MINT = os.getenv("PAPER_SINGLE_PER_MINT", "true").strip().lower() in ("1", "true", "yes", "on")
PAPER_TAKE_PROFIT_PCT = float(os.getenv("PAPER_TAKE_PROFIT_PCT", "0"))
if not 0 <= PAPER_TAKE_PROFIT_PCT < float("inf"):
    raise SystemExit("PAPER_TAKE_PROFIT_PCT must be a finite percentage >= 0")
X_VERIFY_REQUIRED = os.getenv("X_VERIFY_REQUIRED", "false").lower() in ("1", "true", "yes")

# Safety verification: hard mint features go in one batch query,
# RugCheck only for those that passed, and the results sit in the cache.
SAFE_RPC_TIMEOUT = float(os.getenv("SAFE_RPC_TIMEOUT", "4"))      # seconds per RPC batch
TOKEN_INTEL_LOG = os.getenv("TOKEN_INTEL_LOG", "true").lower() != "false"  # feature logging only, no effect on entries
SAFE_HTTP_TIMEOUT = float(os.getenv("SAFE_HTTP_TIMEOUT", "5"))    # seconds for RugCheck
SAFE_TTL_SEC = float(os.getenv("SAFE_TTL_SEC", "600"))            # how long a RugCheck verdict is valid
SAFE_CACHE_MAX = int(os.getenv("SAFE_CACHE_MAX", "20000"))        # cache entry limit
SAFE_WORKERS = int(os.getenv("SAFE_WORKERS", "8"))                # parallel soft checks

TRADE_USD = float(os.getenv("TRADE_USD", "10"))     # paper position size
MAX_RISK_MULT = float(os.getenv("MAX_RISK_MULT", "2.0"))  # max risk multiplier at high confidence
MAX_POSITION_USD = float(os.getenv("MAX_POSITION_USD", "0"))  # 0 = TRADE_USD * MAX_RISK_MULT
if MAX_POSITION_USD <= 0:
    MAX_POSITION_USD = TRADE_USD * MAX_RISK_MULT
SCAN_SOURCES_ALL = ("wallets", "geckoterminal", "gmgn", "dexscreener_boosts", "pumpportal_migration", "pumpportal_new_token")
SCAN_SOURCES_DEFAULT = "geckoterminal,gmgn,dexscreener_boosts"
SCAN_SOURCES = [x for x in (s.strip() for s in os.getenv("SCAN_SOURCES", "geckoterminal,gmgn,dexscreener_boosts").split(","))
                if x in SCAN_SOURCES_ALL] or SCAN_SOURCES_DEFAULT.split(",")
MIN_LIQ = float(os.getenv("MIN_LIQ", "15000"))      # min. pool liquidity (USD)
MIN_AGE_MIN = float(os.getenv("MIN_AGE_MIN", "10")) # we do not enter in the first minutes
MAX_AGE_H = float(os.getenv("MAX_AGE_H", "6"))      # we watch tokens up to 6h old
MIN_SELLS_M5, MIN_BUYERS_M5 = 3, 5                  # no sells = honeypot
MAX_WATCH = int(os.getenv("MAX_WATCH", "100"))
MAX_OPEN_PER_ARM = int(os.getenv("MAX_OPEN_PER_ARM", "10"))
PATTERN_EXTRA_SLOTS = int(os.getenv("PATTERN_EXTRA_SLOTS", "3"))  # PAPER: extra positions above the arm limit for the PATTERN bucket

FEE = 0.005                 # DEX fee + priority fee (per side)
BASE_SLIP = 0.01            # base slippage 1%
MAX_ENTRY_SLIPPAGE_PCT = float(os.getenv("MAX_ENTRY_SLIPPAGE_PCT", "10"))
MAX_EXIT_JUMP = 50          # price > 50x the entry is a bad tick, not a result (paper)
NO_PRICE_CLOSE_MIN = 60      # this many without a price, despite a working source, means: the token cannot be sold
RUG_PENALTY = 0.5           # a penalty for a sudden liquidity drop

SCAN_SEC = float(os.getenv("SCAN_SEC", "150"))
TICK_SEC = float(os.getenv("TICK_SEC", "30"))
POSITION_TICK_SEC = float(os.getenv("POSITION_TICK_SEC", "2"))  # prices of open paper positions; 0 = off
JUP_PRICE_URL = os.getenv("JUP_PRICE_URL", "https://lite-api.jup.ag/price/v3").strip()  # empty = off
JUP_PRICE_SEC = float(os.getenv("JUP_PRICE_SEC", "5"))   # free API: 429 on a query every 2 s
GT_MULTI_BATCHES = 2       # batches of 10 pools per tick; a longer series ends with a 429 and a 30 s pause
QUICK_TIMEOUT = 5          # short: this query sits in the main loop
REPORT_SEC = float(os.getenv("REPORT_SEC", "600"))
OBSERVER_TICK_SEC = float(os.getenv("OBSERVER_TICK_SEC", "60"))  # background analysis of rejections
MIN_N, WINDOW = 30, 60      # champion: min. 30 trades, we evaluate the last 60

STATE_FILE = os.getenv("DEX_STATE_FILE", "dex_state.json")
DEMO_START_USD = float(os.getenv("DEMO_START_USD", "1000"))   # starting balance of the quote wallet
WALLET_FILE = paper_wallet.wallet_file(STATE_FILE)
TRAILS_FILE = price_trail.trails_file(STATE_FILE)
MIN_ENTRY_USD = 1.0                                           # below this we do not open positions

LIVE_MODE = os.getenv("LIVE_MODE", "quote").strip().lower()
if LIVE_MODE == "off":  # the old demo mode was removed - old .env files keep working as quote
    LIVE_MODE = "quote"
_reset_live_switches()
if LIVE_MODE not in ("quote", "live"):
    raise SystemExit(f"LIVE_MODE={LIVE_MODE!r} - allowed: quote | live")
TRADE_SOL = float(os.getenv("TRADE_SOL", "0.05"))
MAX_POOL_EXPOSURE_SOL = float(
    os.getenv("MAX_POOL_EXPOSURE_SOL", str(TRADE_SOL * MAX_RISK_MULT))
)
LIVE_MAX_OPEN = int(os.getenv("LIVE_MAX_OPEN", "2"))
MAX_GLOBAL_EXPOSURE_SOL = float(os.getenv(
    "MAX_GLOBAL_EXPOSURE_SOL",
    str(MAX_POOL_EXPOSURE_SOL * max(1, LIVE_MAX_OPEN)),
))
MAX_LIVE_LOSS_SOL = float(os.getenv("MAX_LIVE_LOSS_SOL", "0.15"))  # kill switch: net loss
MAX_DAILY_LOSS_SOL = float(os.getenv("MAX_DAILY_LOSS_SOL", "0.10"))  # daily loss - halt + exit
MAX_POS_LOSS_SOL = float(os.getenv("MAX_POS_LOSS_SOL", "0.05"))     # loss per position - forced exit
MAX_LIVE_DRAWDOWN_SOL = float(os.getenv("MAX_LIVE_DRAWDOWN_SOL", "0.10"))  # drawdown from the equity peak
HARD_LIMIT_CLOSE_ALL = os.getenv("HARD_LIMIT_CLOSE_ALL", "true").lower() in ("1", "true", "yes")
LIVE_ARM = os.getenv("LIVE_ARM", "").strip()      # empty = champion only
LIVE_MIN_SOL = float(os.getenv("LIVE_MIN_SOL", "0.02"))  # fee buffer
LIVE_TICK_SEC = float(os.getenv("LIVE_TICK_SEC", "5"))
MISSING_RECHECK_SEC = float(os.getenv("MISSING_RECHECK_SEC", "3"))  # re-reading balance 0 before booking a loss
# The LIVE stage ladder (in SOL): empty/0 = disabled, behaviour unchanged. The current stage
# is saved in the state file (start: 1); .env can only tighten the stage limits.
_ls_raw = os.getenv("LIVE_STAGE", "").strip()
LIVE_STAGE = 0
if _ls_raw not in ("", "0"):
    try:
        LIVE_STAGE = int(_ls_raw)
        live_stage.effective_limits(LIVE_STAGE, live_stage.STAGES[1])
    except (ValueError, KeyError):
        raise SystemExit(f"LIVE_STAGE={_ls_raw!r} - allowed: empty | {sorted(live_stage.STAGES)}")
LIVE_STAGE_FILE = os.getenv("DEX_LIVE_STAGE_FILE") or os.path.join(
    os.path.dirname(STATE_FILE), "dex_live_stage.json")
_ENV_CAPS = live_stage.StageCaps(TRADE_SOL, LIVE_MAX_OPEN, MAX_LIVE_LOSS_SOL, MAX_LIVE_DRAWDOWN_SOL)


def _apply_stage(stage):
    """Applies the stage limits to the global constants (min from .env). Read on every use."""
    global TRADE_SOL, LIVE_MAX_OPEN, MAX_LIVE_LOSS_SOL, MAX_LIVE_DRAWDOWN_SOL
    global MAX_POOL_EXPOSURE_SOL, MAX_GLOBAL_EXPOSURE_SOL
    caps = live_stage.effective_limits(stage, _ENV_CAPS)
    TRADE_SOL, LIVE_MAX_OPEN = caps.trade_sol, caps.max_open
    MAX_LIVE_LOSS_SOL, MAX_LIVE_DRAWDOWN_SOL = caps.loss_sol, caps.drawdown_sol
    if not os.getenv("MAX_POOL_EXPOSURE_SOL"):
        MAX_POOL_EXPOSURE_SOL = TRADE_SOL * MAX_RISK_MULT
    if not os.getenv("MAX_GLOBAL_EXPOSURE_SOL"):
        MAX_GLOBAL_EXPOSURE_SOL = MAX_POOL_EXPOSURE_SOL * max(1, LIVE_MAX_OPEN)
    log.warning(f"[STAGE] stage {stage}: {TRADE_SOL} SOL/position, max {LIVE_MAX_OPEN} open, "
                f"strata {MAX_LIVE_LOSS_SOL} SOL, drawdown {MAX_LIVE_DRAWDOWN_SOL} SOL")
MAX_EXIT_SLIPPAGE_BPS = int(os.getenv("MAX_EXIT_SLIPPAGE_BPS", "1500"))
LIVE_TRADES_FILE = os.getenv("DEX_LIVE_TRADES_FILE", "dex_live_trades.csv")
# LIVE decision audit (BLOCKED/WAIT/ABANDONED/NEEDS_REVIEW...). By default next to the LIVE history.
LIVE_DECISIONS_FILE = os.getenv("DEX_LIVE_DECISIONS_FILE") or os.path.join(
    os.path.dirname(LIVE_TRADES_FILE), "dex_live_decisions.jsonl")
# Retention of closed trades (days); 0 = do not delete. Applies to the paper and LIVE CSV files.
TRADE_RETENTION_DAYS = trade_retention.parse_retention_days(os.getenv("TRADE_RETENTION_DAYS", "0"))
WALLET_RETENTION_DAYS = trade_retention.parse_retention_days(os.getenv("WALLET_RETENTION_DAYS", "1"))
# Minimum SOL for fees, below which we do not try to sell.
LIVE_MIN_EXIT_SOL = float(os.getenv("LIVE_MIN_EXIT_SOL", "0.005"))
LIVE_EXIT_RECHECK_SEC = float(os.getenv("LIVE_EXIT_RECHECK_SEC", "60"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dexbot")


STALL_SEC = 180.0       # no loop progress for longer than this = warning, stack and ntfy


class Heartbeat:
    """Main loop progress: the current stage, stage times and hang detection."""

    def __init__(self, clock=time.monotonic, stall_sec=STALL_SEC, idle=None, what="loop"):
        self.what = what
        self.clock, self.stall_sec = clock, stall_sec
        self.stage, self.last = idle or "loop", clock()
        self.idle = idle            # a wait stage of the worker thread: then no progress is normal
        self.thread_id = threading.main_thread().ident      # whose stack to dump
        self.done = {}              # stage -> when it last finished
        self._reported = None       # ``last`` of an already reported hang

    def beat(self):
        self.last = self.clock()

    @contextmanager
    def timed(self, stage):
        outer, self.stage = self.stage, stage
        start = self.clock()
        self.beat()
        try:
            yield
        finally:
            self.beat()
            self.done[stage], self.stage = self.last, outer
            took = self.last - start
            log.log(logging.INFO if took >= 1.0 else logging.DEBUG, f"[time] {stage}: {took:.1f} s")

    def check(self):
        """Once per hang: log, main thread stack, ntfy. True when just reported."""
        last, now = self.last, self.clock()
        if now - last <= self.stall_sec or last == self._reported or self.stage == self.idle:
            return False
        self._reported = last
        stage = self.stage
        ages = ", ".join(f"{k} {now - v:.0f} s ago" for k, v in self.done.copy().items())
        frame = sys._current_frames().get(self.thread_id)
        stack = "".join(traceback.format_stack(frame)) if frame else "(none)"
        msg = f"No progress {self.what} for {now - last:.0f} s, stage: {stage}"
        log.warning(f"[WATCHDOG] {msg}. Last completed: {ages or 'nothing'}\nThread stack:\n{stack}")
        _notify("bot_stalled", f"{time.time():.0f}",
                "CryptoBot: bot stalled" if self.what == "loop" else f"CryptoBot: problem {self.what}", msg)
        return True


HEARTBEAT = Heartbeat()
COPY_HEARTBEAT = Heartbeat(idle="waiting", what="of the copy thread")     # separate, so that copy does not mask a loop hang


def _start_watchdog(interval=10.0):
    HEARTBEAT.beat()        # bot start (reconcile etc.) does not count as downtime

    def loop():
        while True:
            time.sleep(interval)
            try:
                HEARTBEAT.check()
                COPY_HEARTBEAT.check()
            except Exception:
                log.exception("[WATCHDOG] error")
    threading.Thread(target=loop, daemon=True, name="loop-watchdog").start()

try:
    from execution_quality import record as record_execution
except ImportError:
    record_execution = None

try:
    from ml.ml_base.autopsy import pool_condition
    from ml.ml_base.features import features_from_pool
    from ml.ml_base.store import (
        label_outcome, record_decision, record_entry_audit, record_exit_audit,
        record_rejection, record_strategy_manifest, record_strategy_signal,
    )
    from ml.ml_base.market_regime import regime_snapshot_for_audit
    from ml.ml_base.strategy_contract import (
        load_default_manifests, get_manifest, manifest_version,
        StrategySignal, SignalDirection,
    )
except ImportError as e:  # ML capture is optional; it never gates trading.
    pool_condition = features_from_pool = record_decision = None
    label_outcome = record_entry_audit = record_exit_audit = None
    record_rejection = None
    record_strategy_manifest = record_strategy_signal = None
    regime_snapshot_for_audit = None
    load_default_manifests = get_manifest = manifest_version = None
    StrategySignal = SignalDirection = None
    ML_IMPORT_ERROR = str(e)
else:
    ML_IMPORT_ERROR = ""
    try:
        load_default_manifests(register=True)
    except Exception:
        pass

try:
    from ml.ml_base.rejection_observer import (
        RejectionObserver, schedule_from_rejection,
    )
except ImportError:
    RejectionObserver = schedule_from_rejection = None

# ---------- Copy configuration (Stage 11 - advisory/paper) ----------
# COPY_TICK_SEC      - how often (seconds) to check watched wallets for copy signals
# COPY_CONFIDENCE_MIN - signal confidence threshold for auto-copy (low/medium/high, default low)
COPY_TICK_SEC = float(os.getenv("COPY_TICK_SEC", "60"))
COPY_WALLET_BATCH_SIZE = int(os.getenv("COPY_WALLET_BATCH_SIZE", "10"))
COPY_CYCLE_BUDGET_SEC = 60.0    # after this time the cycle ends, the rest of the wallets in the next one
COPY_CONFIDENCE_MIN = os.getenv("COPY_CONFIDENCE_MIN", "low").strip().lower()
if COPY_CONFIDENCE_MIN not in ("unknown", "low", "medium", "high"):
    COPY_CONFIDENCE_MIN = "low"
# auto-copy is disabled by default (paper advisory); turns on only when the user
# explicitly sets COPY_AUTO_COPY=YES. ALWAYS advisory - never executes real transactions.
COPY_AUTO_COPY = os.getenv("COPY_AUTO_COPY", "").upper() == "YES"
# Fail-closed freshness windows for copy events and snapshot gaps.
COPY_MAX_EVENT_AGE_SEC = float(os.getenv("COPY_MAX_EVENT_AGE_SEC", "60"))
COPY_MAX_SNAPSHOT_GAP_SEC = float(os.getenv("COPY_MAX_SNAPSHOT_GAP_SEC", "900"))
# Stage 3: decisions are advisory proposals, always gated by Engine risk.
COPY_DECISION_ENABLED = os.getenv("COPY_DECISION_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
COPY_SIZING_POLICY = os.getenv("COPY_SIZING_POLICY", "FIXED_AMOUNT").strip().upper()
if COPY_SIZING_POLICY not in ("FIXED_AMOUNT", "SOURCE_RATIO", "PORTFOLIO_PERCENT", "RISK_BASED"):
    COPY_SIZING_POLICY = "FIXED_AMOUNT"
COPY_FIXED_SOL = float(os.getenv("COPY_FIXED_SOL", str(TRADE_SOL)))
COPY_SOURCE_RATIO = float(os.getenv("COPY_SOURCE_RATIO", "0.1"))
COPY_PORTFOLIO_PERCENT = float(os.getenv("COPY_PORTFOLIO_PERCENT", "0.05"))
COPY_MAX_QUOTE_AGE_SEC = float(os.getenv("COPY_MAX_QUOTE_AGE_SEC", "10"))
COPY_MAX_PRICE_IMPACT_PCT = float(os.getenv("COPY_MAX_PRICE_IMPACT_PCT",
                                            str(MAX_ENTRY_SLIPPAGE_PCT)))
COPY_MAX_OPEN_POSITIONS = int(os.getenv("COPY_MAX_OPEN_POSITIONS", str(max(1, LIVE_MAX_OPEN))))
COPY_MAX_TOTAL_EXPOSURE_SOL = float(os.getenv(
    "COPY_MAX_TOTAL_EXPOSURE_SOL", str(MAX_GLOBAL_EXPOSURE_SOL)))
COPY_MIN_SOL_RESERVE = float(os.getenv("COPY_MIN_SOL_RESERVE", str(LIVE_MIN_SOL)))
# Stage 4: Paper fills are simulated from verified quotes. No signing path.
COPY_PAPER_EXECUTION_ENABLED = os.getenv(
    "COPY_PAPER_EXECUTION_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
COPY_PAPER_SLIPPAGE_HAIRCUT_BPS = float(
    os.getenv("COPY_PAPER_SLIPPAGE_HAIRCUT_BPS", "50"))
COPY_PAPER_DETECTION_LATENCY_SEC = float(
    os.getenv("COPY_PAPER_DETECTION_LATENCY_SEC", "2"))
COPY_PAPER_EXECUTION_LATENCY_SEC = float(
    os.getenv("COPY_PAPER_EXECUTION_LATENCY_SEC", "1"))
try:  # copying is optional, its absence must not crash the bot
    from ml.ml_base.copy_trading import (
        CopyTrader, CopyWatchlist, CopyDecisionEngine, get_copy_module_status, EVENT_BUY,
        LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE,
    )
    from ml.ml_base.wallet import WalletTracker
    from ml.ml_base.jupiter_quote import JupiterQuoteAdapter
    from ml.ml_base.copy_paper import PaperExecutionAdapter, PaperPositionManager
except Exception as e:  # copy trading unavailable - the bot works without it
    log.warning(f"copy trading disabled: {e}")
    CopyTrader = CopyWatchlist = CopyDecisionEngine = WalletTracker = None
    JupiterQuoteAdapter = None
    PaperExecutionAdapter = PaperPositionManager = None
    LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE = "kol", "smart_money", "whale"
SOL_MINT = "So11111111111111111111111111111111111111112"
# Shadow-live: next to the paper entry we record a real Jupiter quote (quote-only, no wallet).
SHADOW_ENABLED = os.getenv("SHADOW_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")

# ---------- Strategy arms ----------
ARMS = {
    "momentum_fast": dict(kind="momentum", m5=5,  h1=10, tp=0.50, trail=0.05, sl=0.10, max_min=15),
    "momentum_slow": dict(kind="momentum", m5=3,  h1=25, tp=0.50, trail=0.06, sl=0.12, max_min=15),
    "dip_after_pump": dict(kind="dip",     m5=-8, h1=30, tp=0.50, trail=0.04, sl=0.10, max_min=15),
    "buy_flow":      dict(kind="flow",     ratio=1.8, buyers=25, tp=0.50, trail=0.05, sl=0.10, max_min=15),
}

if PHONE:
    import android_settings
    android_settings.apply_rules(ARMS, os.environ)
    MIN_SELLS_M5 = int(os.getenv("PHONE_MIN_SELLS", "3"))
    MIN_BUYERS_M5 = int(os.getenv("PHONE_MIN_BUYERS", "5"))


def entry_signal(c, p):
    """Return True when pool *p* matches the entry rules of strategy arm *c*.

    Each arm has a different idea for entering:
    - momentum: the price rises over a short and a longer window,
    - dip: the price bounced after a drop,
    - flow: buyers outnumber sellers.
    """
    buys, sells = p["buys"], max(p["sells"], 1)
    if c["kind"] == "momentum":
        return p["pc_m5"] >= c["m5"] and p["pc_h1"] >= c["h1"] and buys > sells
    if c["kind"] == "dip":
        return p["pc_h1"] >= c["h1"] and -20 < p["pc_m5"] <= c["m5"] and buys >= 0.7 * sells
    if c["kind"] == "flow":
        if p.get("buyers") is None:
            return False
        ratio = buys / sells if p.get("sells", 0) > 0 else buys
        buyers = p.get("buyers")
        if buyers is None:
            buyers = 0
        return buyers >= c["buyers"] and ratio >= c["ratio"] and p["pc_m5"] > 0
    return False

# ---------- Data sources ----------
def _to_float(value):
    """Convert API values to float; missing/invalid values become 0.0."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0

def _retry_after(resp, attempt):
    """Wait as long as the server says; otherwise exponential with jitter (max 30 s).

    The server sometimes returns Retry-After: 0 - then an immediate retry usually
    also ends with a 429, so we force a minimum wait."""
    after = resp.headers.get("Retry-After") or resp.headers.get("retry-after")
    if after:
        try:
            val = float(after)
            if val > 0:
                return max(1.0, min(30.0, val))
        except ValueError:
            pass
    reset = resp.headers.get("x-ratelimit-reset")
    if reset:
        try:
            val = float(reset) - time.time()
            if val > 0:
                return max(1.0, min(30.0, val))
        except ValueError:
            pass
    return min(30.0, max(1.0, 0.5 * 2 ** attempt + random.random() * 0.5))


def _endpoint_label(url):
    try:
        from rpc_manager import redact_url
        return redact_url(url)
    except Exception:
        return "configured endpoint"


class MinInterval:
    """Minimum gap between requests to a single API; after a 429 a longer pause."""

    def __init__(self, sec, clock=time.monotonic):
        self.sec, self.clock, self._next = sec, clock, 0.0

    def take(self):
        now = self.clock()
        if now < self._next:
            return False
        self._next = now + self.sec
        return True

    def block(self, wait):
        self._next = self.clock() + max(wait, 30.0)


def get_json(url, params=None, headers=None, tries=3, timeout=15, silent=False, on_429=None):
    """Fetches JSON with retry/backoff; after the attempts run out it returns None.

    The bot is resilient to transient API errors: `None` means "no data",
    and not an exception that would stop the loop.
    """
    label = _endpoint_label(url)
    last_status = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            last_status = r.status_code
            if r.status_code == 429 and on_429:
                on_429(_retry_after(r, i))
            if (r.status_code == 429 or 500 <= r.status_code < 600) and i + 1 < tries:
                wait = _retry_after(r, i)
                log.debug(f"GET {label}: {r.status_code}, waiting {wait:.1f}s")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            log.debug(f"GET {label}: {e}")
            if i + 1 < tries:
                time.sleep(min(10.0, 0.5 * 2 ** i + random.random() * 0.5))
    status_note = f" (last status: {last_status})" if last_status is not None else ""
    if silent:
        log.debug("GET %s: could not fetch JSON after %d attempts%s" % (label, tries, status_note))
    else:
        log.warning("GET %s: could not fetch JSON after %d attempts%s" % (label, tries, status_note))
    return None

def _liquidity_metadata(raw):
    # Distinguish an explicit zero from an absent or malformed provider field.
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return {}
    if isinstance(raw, bool) or not isfinite(value) or value < 0:
        return {}
    return {"liq_reported": True, "liq_received_at": time.time()}


import lab as strategy_lab
import meme_wallets


def parse_pool(it):
    """Converts a GeckoTerminal response to the common pool dictionary used by the bot."""
    a = it.get("attributes") or {}
    base = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
    tx = (a.get("transactions") or {}).get("m5") or {}
    pc = a.get("price_change_percentage") or {}
    created = a.get("pool_created_at")
    try:
        age = (time.time() - dt.datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()) / 60
    except Exception:
        age = 1e9
    return dict(pool=a.get("address"), mint=base.split("_", 1)[-1], name=a.get("name"),
                price=_to_float(a.get("base_token_price_usd")),
                liq=_to_float(a.get("reserve_in_usd")), age=age,
                **_liquidity_metadata(a.get("reserve_in_usd")),
                pc_m5=_to_float(pc.get("m5")), pc_h1=_to_float(pc.get("h1")),
                buys=int(tx.get("buys") or 0), sells=int(tx.get("sells") or 0),
                buyers=int(tx.get("buyers") or 0), sellers=int(tx.get("sellers") or 0),
                _source="geckoterminal", _flow_window="m5",
                _lab=strategy_lab.flow("gt", a.get("address"), a.get("volume_usd") or {}, tx.get("buyers")) if LIVE_MODE=="quote" else {})


def parse_ds_pair(it):
    """Normalises a DexScreener pair to the same dictionary as parse_pool()."""
    base = (it.get("baseToken") or {})
    quote = (it.get("quoteToken") or {})
    liq = (it.get("liquidity") or {})
    vol = (it.get("volume") or {})
    pc = (it.get("priceChange") or {})
    txns = (it.get("txns") or {})
    m5 = txns.get("m5") or {}
    created = it.get("pairCreatedAt")
    try:
        age = (time.time() - (created or 0) / 1000.0) / 60.0
    except Exception:
        age = 1e9
    buys = int(m5.get("buys") or 0)
    sells = int(m5.get("sells") or 0)
    buyers_raw = m5.get("buyers")
    sellers_raw = m5.get("sellers")
    buyers = int(buyers_raw) if buyers_raw is not None else None
    sellers = int(sellers_raw) if sellers_raw is not None else None
    return dict(
        pool=it.get("pairAddress"),
        mint=base.get("address"),
        name=base.get("name") or base.get("symbol") or quote.get("symbol"),
        price=_to_float(it.get("priceUsd")),
        liq=_to_float(liq.get("usd")), **_liquidity_metadata(liq.get("usd")),
        age=age,
        pc_m5=_to_float(pc.get("m5")),
        pc_h1=_to_float(pc.get("h1")),
        buys=buys,
        sells=sells,
        buy_tx_count=buys,
        sell_tx_count=sells,
        buyers=buyers,
        sellers=sellers,
        _source="dexscreener", _flow_window="m5",
        _lab=strategy_lab.flow("ds", it.get("pairAddress"), vol, buyers) if LIVE_MODE=="quote" else {},
    )

# key from settings -> risk name "danger" in the RugCheck response
RUGCHECK_RISKS = {
    "top10": "top 10 holders high ownership", "single_holder": "single holder ownership",
    "high_ownership": "high ownership", "lp_unlocked": "large amount of lp unlocked",
    "low_liquidity": "low liquidity", "creator_history": "creator history of rugged tokens",
    "symbol_mismatch": "symbol mismatch", "missing_metadata": "missing metadata",
}
RUGCHECK_IGNORE = {RUGCHECK_RISKS[k.strip()] for k in os.getenv("RUGCHECK_IGNORE", "").split(",")
                   if k.strip() in RUGCHECK_RISKS}

BAD_EXT = {"transferFeeConfig", "permanentDelegate", "transferHook", "nonTransferable", "defaultAccountState",
           "pausableConfig"}      # the issuer can pause transfers, and so also selling

class LiveSource:
    """Fetches new pools and is responsible for the initial token safety verification."""

    H = {"Accept": "application/json;version=20230302"}

    def __init__(self):
        self.s = requests.Session()      # keep-alive: fewer TLS round trips
        self._hard = {}                  # mint -> (ok, reason)  - IMMUTABLE features
        self._soft = {}                  # mint -> (ok, reason, until_when) - RugCheck with a TTL
        self._failed = {}                # mint -> (ok, reason): an RPC error from the last prefetch
        self._multi_backoff_until = 0.0
        self._gt_offset = [0, 0]         # multi queue rotation: [candidates, missing ones]
        self._ds_pools = set()           # DexScreener pair addresses (routing in multi)  # the time until which we skip multi after an API error
        # fast position cycle: at most ~40% of free limits (DS ~300/min, GT ~30/min)
        self._ds_guard = MinInterval(0.5)
        self._gt_guard = MinInterval(5.0)
        self._jup_guard = MinInterval(JUP_PRICE_SEC)

    def _gt_new_pools(self):
        j = get_json(f"{GT}/networks/solana/new_pools", {"page": 1}, self.H)
        pools = [parse_pool(i) for i in (j or {}).get("data", [])]
        if pools:
            log.info(f"GeckoTerminal scan: fetched {len(pools)} pul")
        else:
            log.warning("GeckoTerminal scan: the API returned no pools; try DexScreener")
        return pools

    def _ds_tokens(self, addrs, via=None):
        """DexScreener pairs for a list of mints (up to 30), in the same format as the rest of the scan."""
        ds_headers = {"Accept": "application/json"}
        if DS_API_KEY:
            ds_headers["X-API-Key"] = DS_API_KEY
        j = get_json("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(addrs),
                     None, ds_headers, tries=2, timeout=15) or {}
        pairs = [parse_ds_pair(p) for p in (j.get("pairs") or [])
                 if via != "wallets" or p.get("chainId") == "solana"]
        if via:
            pairs = sorted(pairs, key=lambda p: -(p["liq"] or 0))   # the main pool of the token first
            for p in pairs:
                p["_via"] = via
        return pairs

    def _gmgn_pools(self):
        mints = gmgn.trending(paper=LIVE_MODE == "quote")
        return [p for p in self._ds_tokens(mints, via="gmgn") if p.get("mint") in mints] if mints else []

    def _ds_boosts(self):
        boosts = get_json(DS_BOOSTS, None, {"Accept": "application/json"}, tries=2, timeout=10) or []
        addrs = [b["tokenAddress"] for b in [b for b in boosts if b.get("chainId") == "solana"][:20]
                 if b.get("tokenAddress")]
        return self._ds_tokens(addrs) if addrs else []

    def _pump_pools(self, kind):
        # candidates only give the mint; liquidity, age, RugCheck etc. are checked by the regular scan
        addrs = token_intel.candidates(kind)
        pools = self._ds_tokens(addrs, via=kind) if addrs else []
        if pools:
            log.info(f"Skan {kind}: {len(addrs)} mints, {len(pools)} par")
        return pools

    def new_pools(self):
        """Returns fresh pools from the enabled sources (SCAN_SOURCES), without duplicates by mint."""
        fetchers = {"geckoterminal": self._gt_new_pools,       # order = priority on duplicates
                    "gmgn": self._gmgn_pools,
                    "dexscreener_boosts": self._ds_boosts,
                    "pumpportal_migration": lambda: self._pump_pools("pumpportal_migration"),
                    "pumpportal_new_token": lambda: self._pump_pools("pumpportal_new_token")}
        allp = []
        for name in fetchers:
            if name not in SCAN_SOURCES:
                continue
            try:
                allp += fetchers[name]()
            except Exception as e:
                log.debug(f"Skan {name}: {e}")
        seen = set()
        out = []
        for p in allp:
            mint = p.get("mint")
            if mint and mint in seen:
                continue
            if mint:
                seen.add(mint)
            out.append(p)
            if p.get("_source") == "dexscreener":
                self._ds_pools.add(p["pool"])
        if not out and SCAN_SOURCES != ["wallets"]:
            log.warning(f"Scan: no pools ({'+'.join(SCAN_SOURCES)})")
        return out

    def quick(self, addrs):
        """Pool prices of open positions: DexScreener (up to 30 at once), missing ones from GeckoTerminal (up to 10).

        One attempt and a short timeout; whatever fails to be fetched will be handled by the regular tick."""
        out = []
        if self._ds_guard.take():
            headers = {"Accept": "application/json"}
            if DS_API_KEY:
                headers["X-API-Key"] = DS_API_KEY
            j = get_json(f"{DS}/" + ",".join(addrs[:30]), None, headers, tries=1,
                         timeout=QUICK_TIMEOUT, silent=True, on_429=self._ds_guard.block)
            out = [x for x in map(parse_ds_pair, (j or {}).get("pairs") or []) if x["price"] > 0]
        got = {x["pool"] for x in out}
        missing = [a for a in addrs if a not in got][:10]
        if missing and self._gt_guard.take():
            j = get_json(f"{GT}/networks/solana/pools/multi/{','.join(missing)}", None, self.H, tries=1,
                         timeout=QUICK_TIMEOUT, silent=True, on_429=self._gt_guard.block)
            out += [parse_pool(x) for x in (j or {}).get("data", [])]
        return out

    def jup_prices(self, mints):
        """mint -> USD price from the Jupiter Price API (cache 5 s; DexScreener has 30 s). An empty dict when there is none."""
        if not JUP_PRICE_URL or not mints or not self._jup_guard.take():
            return {}
        j = get_json(JUP_PRICE_URL, {"ids": ",".join(list(mints)[:50])}, {"Accept": "application/json"},
                     tries=1, timeout=QUICK_TIMEOUT, silent=True, on_429=self._jup_guard.block)
        out = {}
        for m, v in (j or {}).items():
            px = _to_float((v or {}).get("usdPrice")) if isinstance(v, dict) else 0.0
            if isfinite(px) and px > 0:
                out[m] = px
        return out

    def multi(self, addrs):
        """Data of many pools: DexScreener first (30 at once), GeckoTerminal only where needed.

        GT gets the pools DS does not know (or without liquidity/age), and entry candidates,
        because only GT reports the number of buyers (the buyers filter and the buy arm_flow)."""
        found = {}
        headers = {"Accept": "application/json"}
        if DS_API_KEY:
            headers["X-API-Key"] = DS_API_KEY

        def limited(name):
            return lambda wait: log.warning(f"multi: {name} 429 (rate limit)")

        for i in range(0, len(addrs), 30):
            try:
                j = get_json(f"{DS}/" + ",".join(addrs[i:i + 30]), None, headers, tries=2, timeout=15,
                             silent=True, on_429=limited("DexScreener")) or {}
                for it in j.get("pairs") or []:
                    p = parse_ds_pair(it)
                    # a pair discovered in GT without liquidity or a date: a zero age/liq would drop it from watching
                    if p["pool"] in self._ds_pools or (p["price"] > 0 and p["liq"] > 0 and it.get("pairCreatedAt")):
                        found[p["pool"]] = p
            except Exception as e:
                log.debug(f"multi: DexScreener: {e}")

        gt_pools = [a for a in addrs if a not in self._ds_pools]
        groups = ([a for a in gt_pools if a in found and cheap_ok(found[a])],   # they need buyers
                  [a for a in gt_pools if a not in found])
        wanted = []
        if time.time() >= self._multi_backoff_until:     # during a pause we do not advance the queue
            for g, group in enumerate(groups):
                start = self._gt_offset[g] % len(group) if group else 0
                part = (group[start:] + group[:start])[:GT_MULTI_BATCHES * 10 - len(wanted)]
                self._gt_offset[g] = start + len(part)
                wanted += part
        got_gt = False

        def gt_limited(wait):
            log.warning("multi: GeckoTerminal 429 (rate limit), 30 s pause")
            self._multi_backoff_until = time.time() + max(wait, 30.0)

        for i in range(0, len(wanted), 10):
            if time.time() < self._multi_backoff_until:
                break
            if i:
                time.sleep(0.5)
            j = get_json(f"{GT}/networks/solana/pools/multi/{','.join(wanted[i:i + 10])}", None, self.H,
                         tries=1, silent=True, on_429=gt_limited)
            if j is None:
                if not got_gt:
                    self._multi_backoff_until = max(self._multi_backoff_until, time.time() + 30.0)
                continue
            got_gt = True
            for x in j.get("data", []):
                p = parse_pool(x)
                found[p["pool"]] = p

        if addrs and not found:
            log.warning("multi: no data from DexScreener and GeckoTerminal")
        return list(found.values())

    # --- safety: hard features in a batch, RugCheck from cache
    @staticmethod
    def _hard_verdict(v):
        """(ok, reason, transient). Mint features are immutable, so the verdict can be kept
        in the cache forever - except an RPC error, which must not be persisted."""
        if v is None:
            return False, "no mint data from RPC", True
        data = v.get("data") if isinstance(v, dict) else None
        parsed = data.get("parsed") if isinstance(data, dict) else None   # jsonParsed; otherwise base64
        info = (parsed or {}).get("info")
        if (not info or parsed.get("type", "mint") != "mint"
                or "decimals" not in info or "supply" not in info):
            return False, "the address is not a mint", False
        if info.get("mintAuthority") is not None:
            return False, "mint authority active (they can mint more tokens)", False
        if info.get("freezeAuthority") is not None:
            return False, "freeze authority active (they can freeze the wallet)", False
        ext = {e.get("extension") for e in (info.get("extensions") or [])}
        if ext & BAD_EXT:
            return False, f"Token-2022 extensions: {sorted(ext & BAD_EXT)}", False
        return True, "ok", False

    def _rpc_hard(self, mints):
        """Hard features for the whole batch: one getMultipleAccounts instead of N queries."""
        out = {}
        for i in range(0, len(mints), 100):
            chunk = mints[i:i + 100]
            r = None
            if RPC_MANAGER is not None:
                r = RPC_MANAGER.post("getMultipleAccounts",
                                     [chunk, {"encoding": "jsonParsed"}],
                                     timeout=SAFE_RPC_TIMEOUT)
            else:
                try:
                    r = self.s.post(RPC, timeout=SAFE_RPC_TIMEOUT, json={
                        "jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                        "params": [chunk, {"encoding": "jsonParsed"}]}).json()
                except Exception:
                    out.update({m: (False, "RPC: no response", True) for m in chunk})
                    continue
            if r is None:
                if not any(m in out for m in chunk):
                    out.update({m: (False, "RPC: no response (all providers unavailable)", True) for m in chunk})
                continue
            if not isinstance(r, dict):
                out.update({m: (False, "RPC: unexpected response", True) for m in chunk})
                continue
            if r.get("error"):
                out.update({m: (False, "RPC: the provider returned an error", True) for m in chunk})
                continue
            vals = list((r.get("result") or {}).get("value") or [])
            vals += [None] * (len(chunk) - len(vals))
            for m, v in zip(chunk, vals):
                out[m] = self._hard_verdict(v)
        return out

    def _rugcheck(self, mint):
        """(ok, reason, TTL). No retry - a quick miss is better than a hung tick."""
        headers = {"X-API-Key": RUGCHECK_API_KEY} if RUGCHECK_API_KEY else None
        j = get_json(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary",
                     headers=headers, timeout=SAFE_HTTP_TIMEOUT, tries=1)
        if j is None:
            return (not REQUIRE_RUGCHECK), "RugCheck unavailable", 60.0
        bad = [r.get("name") for r in (j.get("risks") or []) if str(r.get("level", "")).lower() == "danger"
               and str(r.get("name", "")).lower() not in RUGCHECK_IGNORE]
        if bad:
            return False, f"RugCheck danger: {bad}", SAFE_TTL_SEC
        return True, "ok", SAFE_TTL_SEC

    def prefetch(self, mints):
        """A preliminary, batched check of hard features before the tick loop:
        one RPC query for the whole batch of candidates instead of one per token."""
        self._failed = {}
        todo = [m for m in dict.fromkeys(mints) if m and m not in self._hard]
        if not todo:
            return
        for m, (ok, why, transient) in self._rpc_hard(todo).items():
            if transient:
                self._failed[m] = (ok, why)   # safe() in this tick does not ask a second time
            else:
                self._hard[m] = (ok, why)
        self._trim()

    def safe_many(self, mints):
        mints = [m for m in dict.fromkeys(mints) if m]
        verdict = {m: self._failed[m] for m in mints if m in self._failed}
        todo = [m for m in mints if m not in self._hard and m not in verdict]
        if todo:
            for m, v in self._rpc_hard(todo).items():
                if v[2]:
                    verdict[m] = (v[0], v[1])      # RPC error: the answer applies to this tick only
                else:
                    self._hard[m] = (v[0], v[1])
        now, need_soft, out = time.time(), [], {}
        for m in mints:
            if m in verdict:
                out[m] = verdict[m]
                continue
            ok, why = self._hard[m]
            if not ok:
                out[m] = (False, why)
                continue
            c = self._soft.get(m)
            if c and c[2] > now:
                out[m] = (c[0], c[1])
            else:
                need_soft.append(m)
        if need_soft:
            workers = max(1, min(SAFE_WORKERS, len(need_soft)))
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for m, (ok, why, ttl) in zip(need_soft, ex.map(self._soft_check, need_soft)):
                    self._soft[m] = (ok, why, now + ttl)
                    out[m] = (ok, why)
        self._trim()
        return out

    def _soft_check(self, m):
        """RugCheck for a single mint. Returns (ok, reason, TTL)."""
        return self._rugcheck(m)

    def safe(self, mint):
        """(ok, reason). Conservatively: no data = rejection. Cache-first."""
        return self.safe_many([mint]).get(mint, (False, "no verdict"))

    def _trim(self):
        for c in (self._hard, self._soft):
            if len(c) > SAFE_CACHE_MAX:
                for k in list(c)[:len(c) - SAFE_CACHE_MAX]:
                    del c[k]

# ---------- Engine ----------
def cheap_ok(p):
    """Cheap filters before the expensive verification: liquidity, age, sells, price.

    GeckoTerminal: no sells in 5 min = honeypot (MIN_SELLS_M5).
    """
    sells_ok = p["sells"] >= MIN_SELLS_M5
    buyers = p.get("buyers")
    buyers_ok = buyers is None or buyers == 0 or buyers >= MIN_BUYERS_M5
    return (p["liq"] >= MIN_LIQ and MIN_AGE_MIN <= p["age"] <= MAX_AGE_H * 60
            and sells_ok and buyers_ok and p["price"] > 0)


_SOL_MARKET = (0.0, {})      # (valid until, data); an empty result too, so that a failure does not hold up the loop


def _fetch_sol_market_data():
    """SOL market data with a 60 s memory: the loop asks for it on every entry."""
    global _SOL_MARKET
    if time.monotonic() >= _SOL_MARKET[0]:
        data = _download_sol_market_data()
        _SOL_MARKET = (time.monotonic() + 60, data)
    return dict(_SOL_MARKET[1])


def _download_sol_market_data():
    """Fetches SOL market data for regime classification (best-effort, no look-ahead)."""
    try:
        j = get_json(
            "https://api.coingecko.com/api/v3/coins/solana",
            params={},
            timeout=10,
            tries=1,
            silent=True,
        )
        if not isinstance(j, dict):
            return {}
        market = j.get("market_data") or {}
        price = (market.get("current_price") or {}).get("usd")
        change = market.get("price_change_percentage_24h")
        volume = (market.get("total_volume") or {}).get("usd")
        return {
            "sol_price_usd": price,
            "sol_change_24h": change,
            "volume_24h": volume,
            "timestamp": time.time(),
        }
    except Exception:
        return {}


def _cheap_rejection_reason(p):
    """Map a cheap_ok failure to (reason_code, reason_text)."""
    if p.get("liq", 0) < MIN_LIQ:
        return "LIQUIDITY_TOO_LOW", f"liquidity {p.get('liq')} < {MIN_LIQ}"
    age = p.get("age", 0)
    if not (MIN_AGE_MIN <= age <= MAX_AGE_H * 60):
        return "OTHER", f"age {age} out of range [{MIN_AGE_MIN}, {MAX_AGE_H * 60}]"
    sells = p.get("sells", 0)
    if sells < MIN_SELLS_M5:
        return "OTHER", f"too few sells m5: {sells} < {MIN_SELLS_M5}"
    buyers = p.get("buyers")
    if buyers is not None and not ((buyers == 0) or (buyers >= MIN_BUYERS_M5)):
        return "OTHER", f"too few buyers m5: {buyers} < {MIN_BUYERS_M5}"
    if not (p.get("price", 0) > 0):
        return "MISSING_DATA", "no token price"
    return "OTHER", "cheap_ok failed"


def _rejection_code_for(reason):
    text = str(reason or "")
    low = text.lower()
    if "mint authority" in low or "mint not renounced" in low:
        return "MINT_AUTHORITY"
    if "freeze" in low:
        return "FREEZE_AUTHORITY"
    if "extension" in low:
        return "TOKEN_EXTENSION_RISK"
    if "top-10" in low or "top_10" in low or "holder" in low or "concentrat" in low:
        return "HOLDER_CONCENTRATION"
    if "honeypot" in low or "blacklist" in low or "danger" in low or "flags" in low or "risk" in low:
        return "RISK_FLAG"
    if "sale" in low or "sell" in low or "cannot sell" in low:
        return "SELLABILITY_FAILED"
    if "liquid" in low or "liquidity" in low or "liq" in low:
        return "LIQUIDITY_TOO_LOW"
    if ("no data" in low or "no safety data" in low or "unavailabl" in low or "timeout" in low
            or "rpc" in low or "no verdict" in low):
        return "PROVIDER_UNAVAILABLE"
    if "none" in low or "missing" in low:
        return "MISSING_DATA"
    return "OTHER"


def _rejection_provider_for(reason):
    text = str(reason or "")
    if "X:" in text:
        return "x"
    if "RugCheck" in text:
        return "rugcheck"
    if "RPC" in text or "rpc" in text.lower():
        return "rpc"
    return None


def _record_rejection_safe(**kwargs):
    """Best-effort rejection logging; never affects trading decisions."""
    if record_rejection is None:
        return None
    try:
        return record_rejection(**kwargs)
    except Exception as e:
        log.warning(f"rejection analytics not recorded: {e}")
        return None


def _record_rejection_and_schedule(**kwargs):
    """Record a rejection and queue passive 5/15/30/60-minute observations."""
    rejection_id = _record_rejection_safe(**kwargs)
    if rejection_id and schedule_from_rejection:
        try:
            schedule_from_rejection(
                mint=kwargs.get("mint"),
                pool=kwargs.get("pool"),
                rejection_id=rejection_id,
                source=kwargs.get("source"),
                stage=kwargs.get("stage"),
                reason_code=kwargs.get("reason_code"),
            )
        except Exception as e:
            log.debug(f"rejection observation not scheduled: {e}")
    return rejection_id

_TRADE_LEDGERS = {}


def open_trade_ledger():
    """Trade history ledger for this process: one writing repository per path.

    Creates the file explicitly when it does not exist. Subsequent engines in the same process get this
    the repository itself, because the ledger allows one writer.
    """
    path = default_ledger_path()
    key = str(path.resolve())
    repo = _TRADE_LEDGERS.get(key)
    if repo is None:
        if not path.is_file():
            initialize_ledger(path)
        repo = _TRADE_LEDGERS[key] = SqliteTradeRepository(path)
    return repo


class OrderedSet(dict):
    """A set that remembers insertion order, to trim from the oldest."""

    def add(self, key):
        self[key] = None

    def discard(self, key):
        self.pop(key, None)


class Engine:
    """The heart of the bot: watches pools, opens/closes positions and records results.

    The ledger decides which PAPER positions are open. JSON persists the view
    positions, finished pools and LIVE loss limits.
    """

    def __init__(self, now=time.time, persist=True, executor=None):
        self.now, self.persist, self.executor, self.live_net = now, persist, executor, 0.0
        self._stage = live_stage.StageState(LIVE_STAGE_FILE) if LIVE_STAGE else None
        if self._stage is not None:
            _apply_stage(self._stage.stage)
        self.watch, self.pos, self.done, self.trades = {}, {}, OrderedSet(), []
        self._lab_owners = {}
        self._holder_cache = {}          # mint -> (number of holders or None, when)
        # Trade history (PAPER) lives in the ledger; without saving (persist=False) nothing goes to the database.
        self.ledger = open_trade_ledger() if persist else None
        self.live_peak = 0.0
        self._scan_events_buffer = None
        self._scan_event_error_logged = False
        self.day = dt.date.today()
        self.day_loss = 0.0
        self.halted = False
        self.recovery_required = False
        self.halt_reasons = set()
        self._sol_cache = None
        self._next_live = 0.0
        self.quick_source = None         # set by main(); None = no fast position cycle
        self._next_quick = 0.0
        self._quick_at = {}              # pula -> when the fast cycle last produced a price
        # LIVE buys with an unknown outcome. These are NOT positions: they are not priced nor
        # sold, they block new LIVE entries until manual resolution.
        self.live_review = {}
        self._state_unreadable = False
        self._live_wait_seen = {}
        self.discovery = wallet_discovery.Discovery()
        self._watched_until = 0.0
        self._watched_addresses = set()
        self._copy_trader = CopyTrader() if CopyTrader is not None else None
        self._copy_decider = CopyDecisionEngine(
            risk_authorizer=self.authorize_copy_trade,
            mode="PAPER", policy=COPY_SIZING_POLICY,
            fixed_sol=COPY_FIXED_SOL, source_ratio=COPY_SOURCE_RATIO,
            portfolio_percent=COPY_PORTFOLIO_PERCENT,
            max_quote_age_sec=COPY_MAX_QUOTE_AGE_SEC,
            max_price_impact_pct=COPY_MAX_PRICE_IMPACT_PCT,
            max_event_age_sec=COPY_MAX_EVENT_AGE_SEC,
        ) if CopyDecisionEngine is not None else None
        self._copy_quote_client = None
        self._jup_adapter_lock = threading.Lock()
        self._no_price_since = {}                      # in memory: bot downtime does not count
        self._prices_alive = False
        self._copy_lock = threading.Lock()             # signal source and sell retrying
        self._copy_last_decisions = []
        self._copy_paper = PaperExecutionAdapter(
            detection_latency_sec=COPY_PAPER_DETECTION_LATENCY_SEC,
            execution_latency_sec=COPY_PAPER_EXECUTION_LATENCY_SEC,
            slippage_haircut_bps=COPY_PAPER_SLIPPAGE_HAIRCUT_BPS,
        ) if PaperExecutionAdapter is not None else None
        self._copy_paper_positions = PaperPositionManager() \
            if PaperPositionManager is not None else None
        self._copy_last_fills = []
        self._copy_prev = {}
        self._copy_last_fx = 0.0
        self._copy_wallet_offset = 0
        self._copy_seen_sigs = deque(maxlen=2000)     # (signature, wallet) handled from the webhook
        if persist:
            self._load()

    # --- persistence
    def _load(self):
        """Restores PAPER from the ledger and loads the LIVE limit state from JSON."""
        try:
            with open(STATE_FILE, encoding="utf-8") as fh:
                s = json.load(fh)
            if not isinstance(s, dict) or not isinstance(s.get("pos"), dict) or "done" not in s:
                raise ValueError("required state fields are missing")
            self.pos, self.done, self.live_net = s["pos"], OrderedSet.fromkeys(s["done"]), s.get("live_net", 0.0)
            self.live_review = dict(s.get("live_review") or {})
            self._mark_interrupted_live_operations()
            self.live_peak = float(s.get("live_peak", self.live_peak))
            self.day_loss = float(s.get("day_loss", self.day_loss))
            self.halted = bool(s.get("halted", self.halted))
            self.halt_reasons = set(s.get("halt_reasons") or [])
            self.recovery_required = bool(s.get("recovery_required", False))
            if self.halted and not self.halt_reasons:
                # An older state did not record the halt reason. We keep the block.
                self.halt_reasons.add("unknown")
            saved_day = s.get("day")
            if saved_day:
                try:
                    self.day = dt.date.fromisoformat(saved_day)
                except Exception:
                    self.day = dt.date.today()
            else:
                self.day = dt.date.today()
            day_changed = self.day != dt.date.today()
            if day_changed:
                self.day = dt.date.today()
                self.day_loss = 0.0
                # Only the daily halt expires at the end of the day. Net and drawdown
                # stay latched until a conscious reset.
                self.halt_reasons.discard("daily")
            self.live_peak = max(self.live_peak, self.live_net, 0.0)
            self.halt_reasons |= self._current_hard_limit_reasons()
            self.halted = bool(self.halt_reasons)
        except FileNotFoundError:
            self.recovery_required = False
        except Exception as e:
            log.error(f"state load failed: {e}; recovery required")
            self.recovery_required = True
            self.halted = True
            # We do not overwrite a file we cannot read: it may contain positions.
            self._state_unreadable = True
        # PAPER history from the ledger. A trade without a result (pnl None) does not enter the statistics.
        if self.ledger is not None:
            try:
                journal = self.ledger.load_open_positions()
                self._check_live_ledger_state(journal)
                self._restore_paper_positions(journal)
                rows = self.ledger.history_rows("PAPER")
                # transferred from another device are for viewing and training only, they do not steer the engine
                own = [r for r in rows if r["source"] != "transfer"]
                usable = [r for r in own if r["pnl_pct"] is not None and r["pnl_usd"] is not None]
                self.trades.extend(usable)
                if len(usable) != len(own):
                    log.warning(f"PAPER history: skipped {len(own) - len(usable)} "
                                "trades without a result")
            except LedgerError as e:
                log.error(f"PAPER history was not loaded from the ledger: {e}")
                raise

        for pos in self.pos.values():
            self.watch[pos["pool"]] = {"p": {"pool": pos["pool"]}, "safe": None}

    def _restore_paper_positions(self, journal):
        """SQLite decides whether a position is alive. JSON keeps the last market state."""
        open_paper = {entry.position.position_id: entry.position for entry in journal
                      if entry.position.mode == "PAPER"}
        for key, pos in list(self.pos.items()):
            if not pos.get("real") and pos.get("position_id") and pos["position_id"] not in open_paper:
                status = self.ledger.position_status(pos["position_id"])
                if status not in ("CLOSED", "ABANDONED"):
                    raise LedgerError(f"[PAPER] the journal does not confirm the position close {key}")
                del self.pos[key]
                self.done.add(key)

        for stored in open_paper.values():
            key = f"{stored.pool}|{stored.arm}"
            snapshot = self.pos.get(key)
            if snapshot is not None and (
                    snapshot.get("real") or snapshot.get("position_id") not in (None, stored.position_id)
                    or snapshot.get("mint") != stored.mint or snapshot.get("t0") != stored.entry_ts):
                raise LedgerError(f"[PAPER] conflicting open positions for {key}")
            if not stored.pool or stored.arm not in ARMS or not stored.entry_price or stored.qty is None:
                raise LedgerError(f"[PAPER] incomplete open position {stored.position_id}")
            params = stored.params or {}
            # An older journal may not store the market ref or the entry liquidity.
            ref = params.get("ref") or stored.entry_price
            pos = dict(ref=ref, peak=ref, liq0=0)
            if "tp" in params:
                pos["paper_tp"] = params["tp"]
            pos.update(stored.state or {})
            pos.update(snapshot or {})
            pos.update(position_id=stored.position_id, pool=stored.pool, arm=stored.arm,
                       mint=stored.mint, name=stored.name or stored.mint, entry=stored.entry_price,
                       t0=stored.entry_ts, qty=stored.qty, usd=stored.size_usd,
                       decision_id=stored.decision_id, real=False, awaiting_price=True)
            self.pos[key] = pos
            self.done.add(key)

    def _check_live_ledger_state(self, journal):
        """Guard against a missing or stale JSON snapshot at startup."""
        journal_ids = {entry.position.position_id for entry in journal if entry.position.mode == "LIVE"}
        tracked_ids = {pos.get("position_id") for pos in self.pos.values() if pos.get("real")}
        tracked_ids.update(item["position"]["position_id"] for item in self.live_review.values()
                           if (item.get("position") or {}).get("position_id"))
        if journal_ids != tracked_ids or self.ledger.unresolved_executions():
            self.recovery_required = True
            log.error("[LIVE] the state does not match the ledger or the execution is unresolved. "
                      "A required reconciliation before new entries.")

    def _save(self):
        """Saves positions, history and the LIVE limit state, if persistence is enabled."""
        if not self.persist:
            return True
        if self._state_unreadable:
            log.error(f"state save skipped: {STATE_FILE} was not read and is not "
                      "overwritten; fix the file and start the bot again")
            return False
        done = list(self.done)
        if len(done) > 5000:                        # state must not grow without bound; the oldest drop out
            done = done[-5000:]
            self.done = OrderedSet.fromkeys(done)
        payload = {"wallet_discovery": self.discovery.snapshot(), "pos": self.pos, "done": done, "live_net": self.live_net,
                   "live_peak": self.live_peak, "day_loss": self.day_loss,
                   "halted": self.halted, "halt_reasons": sorted(self.halt_reasons),
                   "day": self.day.isoformat(),
                   "recovery_required": self.recovery_required,
                   "live_review": self.live_review}
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, STATE_FILE)
            return True
        except Exception as e:
            log.error(f"state save failed: {e}")
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False

    def _write_trade(self, row):
        """Paper: closing a position in the ledger. A write error propagates upward.

        The position stays open and the next tick will retry the close. A repeated
        closing the same position does not create a second trade. To the history in
        memory only after a durable write.
        """
        if self.ledger is None:
            self.trades.append(row)
            return True
        if not row.get("position_id"):
            raise LedgerError(f"paper: no position_id for {row.get('name')}; I am not saving")
        result = self.ledger.close_position(TradeClosed(
            position_id=row["position_id"], exit_ts=float(row["ts"]), reason=row["reason"],
            exit_price=row["exit_price"], pnl_usd=row["pnl_usd"], pnl_pct=row["pnl_pct"],
            hold_min=row["hold_min"]))
        row["trade_id"] = result.trade_id
        if result.created:
            self.trades.append(row)
        return result.created

    def _ledger_open_paper(self, pos):
        """Opens a PAPER position in the ledger and records its ``position_id``. False = it failed."""
        if self.ledger is None:
            return True
        try:
            position_id = pos.get("position_id") or new_position_id()
            self.ledger.open_position(PositionOpen(
                position_id=position_id, mode="PAPER", arm=pos["arm"], mint=pos["mint"],
                entry_ts=float(pos["t0"]), pool=pos.get("pool"), name=pos.get("name"),
                entry_price=pos.get("entry"), qty=pos.get("qty"), size_usd=pos.get("usd"),
                params={"tp": pos["paper_tp"], "ref": pos["ref"]} if "paper_tp" in pos else None,
                decision_id=pos.get("decision_id"),
                link_confidence="exact" if pos.get("decision_id") else "none",
                state=dict(pos, position_id=position_id)))
            pos["position_id"] = position_id
            return True
        except LedgerError as e:
            log.error(f"[{pos['arm']}] the opening was not recorded {pos.get('name')} in the ledger: {e}")
            return False

    def adopt_unledgered_paper(self):
        """PAPER positions opened before the switch to the ledger get a ledger entry."""
        if self.ledger is None:
            return
        for key, pos in list(self.pos.items()):
            if pos.get("real") or pos.get("position_id"):
                continue
            if not self._ledger_open_paper(pos):
                log.error(f"[PAPER] {pos.get('name')}: not accepted into the ledger, stays unrecorded")
            else:
                self._save()

    def prune_paper_history(self, days):
        """PAPER history retention in the ledger: archive, then delete. Returns a report."""
        cutoff = self.now() - days * 86400.0
        archive_dir = os.getenv("DEX_LEDGER_ARCHIVE_DIR") or str(
            default_ledger_path().parent / "archive")
        report = self.ledger.prune_paper(cutoff, archive_dir, apply=True)
        if report["applied"]:
            log.warning(f"[RETENTION] PAPER: removed {report['deleted']} trades older than "
                        f"{days:g} days; archive: {report['archive']}")
        return report

    # --- scan of new pools
    def scan(self, src):
        """Adds new pools to the watch and enforces the MAX_WATCH limit."""
        self._add_pools(src.new_pools() or [])

    def scan_wallets(self, src):
        if LIVE_MODE != "quote":
            return
        known = {w["p"].get("mint") for w in self.watch.values()}
        batch = [m for m in self.discovery.take() if m not in known]
        if not batch:
            return
        pools = {}
        for pair in src._ds_tokens(batch, via="wallets"):
            if pair["mint"] in batch and pair["pool"] and pair["price"] > 0:
                pools.setdefault(pair["mint"], pair)  # sorted by liquidity
        src._ds_pools.update(p["pool"] for p in pools.values())
        self._add_pools(pools.values())
        if not self.watch:
            self._save()  # tick skips the save without open pools

    def _add_pools(self, pools):
        done = self.done_pools()
        events = []
        for p in pools:
            if p.get("pool") and p["pool"] not in self.watch and p["pool"] not in done:
                self.watch[p["pool"]] = {"p": p, "safe": None}
                events.append(self._scan_event_from_pool(p, "discovered", "UNKNOWN", None))
        if len(self.watch) > MAX_WATCH:             # keep those with positions, then the PATTERN buckets, then the highest liquidity
            keep = {v["pool"] for v in self.pos.values()}
            pkeys = self._pattern_keys()
            rest = sorted((k for k in self.watch if k not in keep),
                          key=lambda k: (not self._matches_pattern(self.watch[k]["p"], pkeys),
                                         -self.watch[k]["p"].get("liq", 0)))
            for k in rest[MAX_WATCH - len(keep):]:
                del self.watch[k]
        self._flush_scan_events(events)

    @staticmethod
    def _pattern_keys():
        if not memory:
            return set()
        try:
            return memory.pattern_keys()
        except Exception:
            return set()

    @staticmethod
    def _matches_pattern(p, keys, arms=None):
        """True when pool *p* falls into an active PATTERN bucket of any (or the given) arm."""
        if not keys or not p.get("liq"):
            return False
        return any(memory.bucket(arm, p.get("liq", 0), p.get("age", 0), p.get("pc_m5", 0)) in keys
                   for arm in (arms or ARMS))

    def done_pools(self):
        """Return pools already rejected or finished, so scanning can skip them."""
        pools = set()
        for key in self.done:
            if key.startswith("REJ|"):
                pools.add(key[len("REJ|"):])
            else:
                pools.add(key.split("|", 1)[0])
        return pools

    # --- tick (paper + entries)
    def tick(self, src):
        """One cycle: refresh data, manage positions, check filters and entries."""
        if not self.watch:
            return
        start = self.now()
        events = []
        self._scan_events_buffer = events
        self.pulse()
        with HEARTBEAT.timed("multi"):
            snaps = {p["pool"]: p for p in (src.multi(list(self.watch)) or [])}
        snap_at = time.monotonic()
        self._prices_alive = any((p.get("price") or 0) > 0 for p in snaps.values())
        self.pulse()
        pend = [p["mint"] for pool, w in self.watch.items()
                if w.get("safe") is None and start >= w.get("safety_retry_at", 0)
                and (p := snaps.get(pool)) and p.get("mint") and cheap_ok(p)]
        if pend:
            src.prefetch(pend)
            self.pulse()
        pos_before_keys = set(self.pos)
        for pool, w in list(self.watch.items()):
            self.pulse()                    # src.safe / x_verify below can be slow
            p = snaps.get(pool)
            # after a fresher price from the fast cycle an older snapshot must not trigger the exit
            if self._quick_at.get(pool, 0) < snap_at:
                self._manage_pool(pool, p)
            if not p:
                continue
            w["p"] = p
            has_pos = any(v["pool"] == pool for v in self.pos.values())
            if not has_pos and (p["age"] > MAX_AGE_H * 60 or "REJ|" + pool in self.done):
                del self.watch[pool]
                continue
            if w["safe"] is None:
                if not cheap_ok(p):
                    if not w.get("_cheap_rejected"):
                        w["_cheap_rejected"] = True
                        code, text = _cheap_rejection_reason(p)
                        _record_rejection_and_schedule(
                            mint=p.get("mint"), pool=pool,
                            source=p.get("_source", "geckoterminal"),
                            stage="cheap_filter", reason_code=code,
                            reason_text=text, provider=None,
                            metadata={"liq": p.get("liq"), "age": p.get("age"),
                                      "sells": p.get("sells"), "buyers": p.get("buyers"),
                                      "price": p.get("price"),
                                      **({k: p.get(k) for k in ("buys","sellers","pc_m5","pc_h1")}
                                         if LIVE_MODE=="quote" else {}),
                                      **(p.get("_lab") or {})},
                        )
                        events.append(self._scan_event_from_pool(p, "rejected", "UNKNOWN", f"{code}: {text}"))
                elif start >= w.get("safety_retry_at", 0):
                    w["safe"] = src.safe(p["mint"])
                    log.info(f"{p['name']}: safety -> {w['safe']}")
                    if not w["safe"][0]:
                        code = _rejection_code_for(w["safe"][1])
                        if code == "PROVIDER_UNAVAILABLE":
                            events.append(self._scan_event_from_pool(p, "evaluated", "UNKNOWN", code))
                            w["safe"] = None
                            w["safety_retry_at"] = self.now() + 30
                            continue
                        _record_rejection_and_schedule(
                            mint=p.get("mint"), pool=pool,
                            source=p.get("_source", "geckoterminal"),
                            stage="safety",
                            reason_code=code,
                            reason_text=w["safe"][1],
                            provider=_rejection_provider_for(w["safe"][1]),
                            metadata={"pool": pool},
                        )
                        events.append(self._scan_event_from_pool(
                            p, "rejected", "FAIL",
                            f"{code}: {w['safe'][1]}"))
                        self.done.add("REJ|" + pool)
                        if not has_pos:
                            del self.watch[pool]
                        continue
                    events.append(self._scan_event_from_pool(p, "evaluated", "PASS", None))
                    if X_VERIFY_REQUIRED:
                        social_ok, social_why = (
                            x_verify.verify_token(p["mint"]) if x_verify else
                            (False, "X: verifier unavailable")
                        )
                        log.info(f"{p['name']}: X verification -> {(social_ok, social_why)}")
                        if not social_ok:
                            if "API unavailable" in social_why or "verifier unavailable" in social_why:
                                events.append(self._scan_event_from_pool(p, "evaluated", "UNKNOWN",
                                                                         "PROVIDER_UNAVAILABLE"))
                                w["safe"] = None
                                w["safety_retry_at"] = self.now() + 30
                                continue
                            _record_rejection_and_schedule(
                                mint=p.get("mint"), pool=pool,
                                source=p.get("_source", "geckoterminal"),
                                stage="x_verification",
                                reason_code="PROVIDER_UNAVAILABLE" if "API unavailable" in social_why or "no X_BEARER_TOKEN" in social_why else "MISSING_DATA",
                                reason_text=social_why, provider="x",
                                metadata={"pool": pool},
                            )
                            events.append(self._scan_event_from_pool(
                                p, "rejected", "PASS",
                                f"{'PROVIDER_UNAVAILABLE' if 'API unavailable' in social_why or 'no X_BEARER_TOKEN' in social_why else 'MISSING_DATA'}: {social_why}"))
                            self.done.add("REJ|" + pool)
                            w["safe"] = (False, social_why)
                            if not has_pos:
                                del self.watch[pool]
                            continue
                    if ai_advisor:
                        ai_advisor.note_ask(p, "safe")
                        if ai_advisor.MODE != "shadow":   # shadow asks only at entry (_entries)
                            ai_advisor.schedule(p)
            if (w.get("safe") and w["safe"][0] and cheap_ok(p)
                    and (memory is None or memory.db_available())):
                events.append(self._scan_event_from_pool(p, "shortlisted", "PASS", None))
                events[-1]["reason"] = self._entries(pool, p)
            elif w.get("safe") and w["safe"][0] and cheap_ok(p):
                log.warning("shared DB unavailable; new paper entries paused")
        try:
            if memory is not None:
                memory.sync_outbox()
        except Exception:
            pass
        self._save()

        new_keys = [k for k in self.pos if k not in pos_before_keys]
        for key in new_keys:
            pos = self.pos[key]
            p = snaps.get(pos.get("pool"))
            if p is not None:
                ev = self._scan_event_from_pool(p, "entered", "PASS", None)
                ev["arm"] = pos.get("arm") or key.rsplit("|", 1)[-1]
                events.append(ev)

        evaluated_count = sum(1 for e in events if e.get("stage") == "evaluated")
        rejected_count = sum(1 for e in events if e.get("stage") == "rejected")
        shortlisted_count = sum(1 for e in events if e.get("stage") == "shortlisted")
        entered_count = len(new_keys)
        sources = [p.get("_source") for p in snaps.values() if p.get("_source")]
        provider_used = max(set(sources), key=sources.count) if sources else None
        self._record_scan_cycle_safe({
            "ts": start,
            "duration": self.now() - start,
            "pools_fetched": len(snaps),
            "unique_tokens": len({p.get("mint") for p in snaps.values() if p.get("mint")}),
            "evaluated": evaluated_count,
            "rejected": rejected_count,
            "shortlisted": shortlisted_count,
            "entered": entered_count,
            "provider_used": provider_used,
            "error": None if snaps else "no snapshots",
        })
        self._flush_scan_events(events)
        try:
            if scan_events is not None:
                scan_events.prune_scan_events()
        except Exception:
            if not self._scan_event_error_logged:
                log.warning("scanner events prune failed")
                self._scan_event_error_logged = True
        self._scan_events_buffer = None

    def _scan_event_from_pool(self, p, stage, security, reason):
        buys = p.get("buys", 0) or 0
        sells = p.get("sells", 0) or 0
        txns = p.get("txns")
        if txns is None:
            txns = buys + sells
        return {
            "ts": self.now(),
            "mint": p.get("mint"),
            "pool": p.get("pool"),
            "symbol": p.get("name"),
            "stage": stage,
            "reason": reason,
            "security": security,
            "age_min": p.get("age"),
            "liq_usd": p.get("liq"),
            "vol_5m": p.get("vol_5m", p.get("volume")),
            "txns": txns,
            "price": p.get("price"),
            "arm": None,
        }

    def _flush_scan_events(self, events):
        if not events:
            return
        if scan_events is None:
            return
        try:
            scan_events.record_scan_events(events)
            if PHONE:
                for event in events:
                    if event.get("stage") == "shortlisted" and event.get("mint"):
                        _notify("candidate", event["mint"], "Watched candidate",
                                str(event.get("symbol") or event["mint"])[:48])
        except Exception as e:
            if not self._scan_event_error_logged:
                log.warning(f"scanner events not recorded: {e}")
                self._scan_event_error_logged = True

    def _record_scan_cycle_safe(self, cycle):
        if scan_events is None:
            return
        try:
            scan_events.record_scan_cycle(cycle)
        except Exception as e:
            if not self._scan_event_error_logged:
                log.warning(f"scanner cycle not recorded: {e}")
                self._scan_event_error_logged = True

    def _record_scan_event_safe(self, event):
        if scan_events is None:
            return
        try:
            scan_events.record_scan_event(**event)
        except Exception as e:
            if not self._scan_event_error_logged:
                log.warning(f"scanner event not recorded: {e}")
                self._scan_event_error_logged = True

    def _record_buffered_scan_event(self, p, stage, security, reason, arm=None):
        ev = self._scan_event_from_pool(p, stage, security, reason)
        ev["arm"] = arm
        buf = getattr(self, "_scan_events_buffer", None)
        if buf is None:
            self._record_scan_event_safe(ev)
        else:
            buf.append(ev)

    def _risk_mult(self, arm, c, p):
        """Position size multiplier: more risk only when good signals coincide."""
        mult = 1.0
        # liquidity: greater = smaller slippage, safer to scale
        if p["liq"] >= 100000:
            mult += 0.75
        elif p["liq"] >= 50000:
            mult += 0.5
        elif p["liq"] >= 2 * MIN_LIQ:
            mult += 0.25
        # margin above the signal threshold
        if c.get("kind") == "momentum":
            if p["pc_m5"] >= c["m5"] + 25:
                mult += 0.5
            elif p["pc_m5"] >= c["m5"] + 10:
                mult += 0.25
            if p["pc_h1"] >= c["h1"] + 25:
                mult += 0.25
        elif c.get("kind") == "dip":
            if p["pc_h1"] >= c["h1"] + 20:
                mult += 0.25
            if p["pc_m5"] <= c["m5"] - 5:
                mult += 0.25
        elif c.get("kind") == "flow":
            ratio = p["buys"] / max(p["sells"], 1)
            if ratio >= c["ratio"] * 2:
                mult += 0.5
            elif ratio >= c["ratio"] * 1.5:
                mult += 0.25
            buyers = 0 if p.get("buyers") is None else p.get("buyers", 0)
            if buyers >= c["buyers"] * 2:
                mult += 0.25
        # buy pressure
        ratio = p["buys"] / max(p["sells"], 1)
        if ratio >= 3:
            mult += 0.25
        buyers = 0 if p.get("buyers") is None else p.get("buyers", 0)
        if buyers >= 50:
            mult += 0.25
        # memory: a good bucket strengthens risk
        if memory:
            try:
                if memory.pattern(arm, p["liq"], p["age"], p["pc_m5"]):
                    mult += 0.5
            except Exception:
                pass
        # AI: high confidence strengthens risk
        if ai_advisor:
            try:
                conf = ai_advisor.confidence(p.get("mint"))
                if conf is not None and conf >= 0.8:
                    mult += 0.5
                elif conf is not None and conf >= 0.6:
                    mult += 0.25
            except Exception:
                pass
        return min(mult, MAX_RISK_MULT)

    def _adaptive_allowed_arms(self):
        """Returns the arms allowed by the active adaptive profile (or all of them).

        Status WAIT -> an empty set (no entries). The ranking is empty -> WAIT (if
        PAPER_ADAPTIVE_WAIT), otherwise all arms.
        """
        if not PAPER_ADAPTIVE_MODE:
            return set(ARMS)
        try:
            from ml.ml_base.adaptive_strategy import get_active_adaptive_profile
            profile = get_active_adaptive_profile()
            if profile is not None:
                status = str(profile.get("status", "")).upper()
                if status == "WAIT" and PAPER_ADAPTIVE_WAIT:
                    return set()
                ranking = profile.get("ranking") or profile.get("recommended_ranking") or []
                if ranking:
                    allowed = set(ranking) & set(ARMS)
                    # limit on the number of active arms
                    max_arms = None
                    if PAPER_ADAPTIVE_MAX_ARMS:
                        try:
                            max_arms = int(PAPER_ADAPTIVE_MAX_ARMS)
                        except ValueError:
                            max_arms = None
                    meta = profile.get("evidence") or {}
                    if max_arms is None and isinstance(meta, dict):
                        ma = meta.get("max_strategies")
                        if ma is not None:
                            try:
                                max_arms = int(ma)
                            except (TypeError, ValueError):
                                max_arms = None
                    if max_arms is not None and max_arms > 0 and len(allowed) > max_arms:
                        # keep the ranking order
                        ordered = [a for a in ranking if a in allowed]
                        allowed = set(ordered[:max_arms])
                    if allowed:
                        return allowed
                    if PAPER_ADAPTIVE_WAIT:
                        return set()
        except Exception as e:
            log.debug(f"adaptive profile unavailable: {e}")
        return set(ARMS)

    def _adaptive_allocation_for_arm(self, arm):
        """Returns the allocation multiplier for an arm (1.0 if there is no profile/allocation)."""
        if not (PAPER_ADAPTIVE_MODE and PAPER_ADAPTIVE_ALLOCATION):
            return 1.0
        try:
            from ml.ml_base.adaptive_strategy import get_active_adaptive_profile
            profile = get_active_adaptive_profile()
            if profile:
                alloc = None
                ev = profile.get("evidence") or {}
                if isinstance(ev, dict):
                    alloc = ev.get("allocation")
                if not alloc:
                    alloc = profile.get("allocation")
                if isinstance(alloc, dict) and arm in alloc:
                    # normalize: allocation is a weight 0..1; scale relative to equal share
                    n = max(1, len(alloc))
                    equal = 1.0 / n
                    w = float(alloc[arm])
                    if equal > 0:
                        return max(0.1, min(3.0, w / equal))
        except Exception as e:
            log.debug(f"adaptive allocation unavailable: {e}")
        return 1.0

    def _free_cash(self):
        """Free USD in the quote wallet: start + deposits - open paper positions + result of the closed ones."""
        open_cost = sum(TRADE_USD if pos.get("usd") is None else pos["usd"]
                        for pos in self.pos.values() if not pos.get("real"))
        pnl = (self.ledger.paper_realized_pnl() if self.ledger is not None
               else sum(t["pnl_usd"] for t in self.trades))
        return paper_wallet.free_cash(DEMO_START_USD, paper_wallet.deposits_total(WALLET_FILE),
                                      open_cost, pnl)

    def _entries(self, pool, p):
        """Evaluate every strategy arm for one pool and open paper/live entries."""
        if PHONE:
            import android_settings
            import shadow_wallet as sw
            if not android_settings.active(time.localtime().tm_hour, int(os.getenv("PHONE_HOUR_FROM", "0")),
                                           int(os.getenv("PHONE_HOUR_UNTIL", "24"))):
                return
            with sw.connection(sw.database(os.environ["DEX_STATE_FILE"])) as db:
                if sw.control(db)[0]["mode"] == "paused":
                    return
        watch = self.watch.get(pool)
        if watch is not None and self.now() < watch.get("quote_retry_at", 0):
            return
        if (LIVE_MODE == "quote" and PAPER_MIN_LIQUIDITY_USD > 0
                and p["liq"] < PAPER_MIN_LIQUIDITY_USD):
            self._record_buffered_scan_event(p, "rejected", "PASS", "PAPER_MIN_LIQUIDITY")
            return
        # In comparison mode the arms may share the first round of entries.
        if any(k.startswith(pool + "|") for k in self.pos):
            return
        allowed_arms = self._adaptive_allowed_arms() - PAPER_DISABLED_ARMS
        nosig = []
        for arm, c in ARMS.items():
            if arm not in allowed_arms:
                continue
            key = f"{pool}|{arm}"
            if key in self.pos or key in self.done:
                continue
            open_n = sum(1 for k in self.pos if k.endswith("|" + arm))
            if open_n >= MAX_OPEN_PER_ARM:
                if (open_n >= MAX_OPEN_PER_ARM + PATTERN_EXTRA_SLOTS
                        or (LIVE_MODE == "live" and self._is_live_arm(arm))
                        or not self._matches_pattern(p, self._pattern_keys(), (arm,))):
                    continue
            if not entry_signal(c, p):
                nosig.append(arm)
                continue
            live_decision = LIVE_MODE == "live" and self._is_live_arm(arm)
            if (PAPER_SINGLE_PER_MINT and not live_decision and
                    any(not v.get("real") and v.get("mint") == p["mint"] for v in self.pos.values())):
                self._record_buffered_scan_event(p, "rejected", "PASS", "PAPER_MINT_OPEN", arm)
                continue
            if memory:
                mem_ok, mem_why = memory.check(arm, p["liq"], p["age"], p["pc_m5"])
                if not mem_ok:
                    log.info(f"[{arm}] MEMORY blocks {p['name']}: {mem_why}")
                    self.done.add(key)
                    self._record_buffered_scan_event(p, "rejected", "PASS",
                                                    f"MEMORY_BLOCK: {mem_why}", arm)
                    continue
            if ai_advisor:
                ai_advisor.note_ask(p, "entry", arm)
                if ai_advisor.MODE == "shadow":
                    ai_advisor.schedule(p)   # only tokens the bot really wants to buy: the report joins only those
            # === Position Sizing Diagnostics (CORRECTED) ===
            traade_usd_base = TRADE_USD  # From .env - user's intentional setting

            cohort_mult = 1.0
            if not (LIVE_MODE == "live" and self._is_live_arm(arm)) and not str(p.get("mint", "")).endswith("pump"):
                cohort_mult = PAPER_NONPUMP_SIZE_MULT
                if cohort_mult <= 0:
                    self.done.add(key)
                    self._record_buffered_scan_event(p, "rejected", "PASS", "NONPUMP_MINT", arm)
                    continue

            risk_mult = self._risk_mult(arm, c, p)
            # risk_mult: starts at 1.0, +0.5 if conf>=0.8, +0.25 if conf>=0.6, capped at MAX_RISK_MULT

            alloc_mult = self._adaptive_allocation_for_arm(arm)
            base_usd = TRADE_USD * risk_mult * alloc_mult * cohort_mult
            ml = None
            if ML_LEARNER_SHADOW:  # shadow: log only; active: size multiplier in PAPER (20% of entries = control group)
                try:
                    from ml.ml_base.strategy_learner import decide
                    ml = decide(p.get("mint") or c.get("mint"), arm, p["liq"], p["age"], p["pc_m5"], alloc_mult,
                                mode=ML_LEARNER_MODE, live=(LIVE_MODE == "live" and self._is_live_arm(arm)),
                                veto_enabled=ML_LEARNER_VETO)
                    if ml["veto"]:
                        self.done.add(key)
                        self._record_buffered_scan_event(p, "rejected", "PASS", "ML_VETO", arm)
                        continue
                    alloc_mult *= ml["mult"]
                except Exception as e:
                    log.warning(f"[ML] decide skipped: {e}")
            # alloc_mult: 1.0 when PAPER_ADAPTIVE_MODE=false; otherwise computed from adaptive profile

            # KEY CALCULATIONS (all values visible in log)
            usd_before_limit = TRADE_USD * risk_mult * alloc_mult * cohort_mult
            # For TRADE_USD=1000, risk_mult=1.75, alloc_mult=1.0: usd_before_limit = 1750

            max_pos = TRADE_USD * MAX_RISK_MULT
            if not live_decision and MAX_POSITION_USD > 0:
                max_pos = MAX_POSITION_USD
            usd = min(usd_before_limit, max_pos)
            if not live_decision:
                # A wallet like a real one: we will not spend more than is free. No funds
                # does not enter `done`, so the entry will return after a deposit or a position close.
                cash = self._free_cash()
                if cash < MIN_ENTRY_USD:
                    log.info(f"[{arm}] no free funds (${cash:.2f}) for {p['name']}")
                    continue
                if usd > cash:
                    log.info(f"[SIZING-CASH] {p['name']}: {usd:.2f} -> {cash:.2f} (free funds)")
                    usd = cash
            sol_target = min(TRADE_SOL * risk_mult * alloc_mult, TRADE_SOL * MAX_RISK_MULT)
            # For above example: usd = min(1750, 2000) = 1750

            # --- ZERO/VALIDATION CHECK: usd must be positive before slippage validation ---
            # If usd is zero or negative, reject the entry before slippage calculation
            # and before writing to self.pos. This preserves separation of Paper/Live.
            if usd <= 0:
                log.info(f"[SIZING-REJECT] Zero/negative position size usd={usd:.2f} for [{arm}] {p['name']}: rejected for a zero/negative position size")
                self.done.add(key)
                self._record_buffered_scan_event(
                    p, "rejected", "PASS",
                    f"ZERO_SIZE: position size {usd:.2f} USD <= 0",
                    arm)
                continue
            # -----------------------------------------------------------

            if not isfinite(p["liq"]) or p["liq"] <= 0:
                continue

            # MAXIMUM ACCEPTABLE POSITION for slippage limit
            max_acceptable_usd = int((MAX_ENTRY_SLIPPAGE_PCT/100 - BASE_SLIP) * p["liq"] / 2)
            # For MAX_ENTRY_SLIPPAGE_PCT=10, liq=6123: max_acceptable_usd = int((0.10-0.01)*6123/2) = 275

            # INTELLIGENT LIQUIDITY HANDLING: proportional reduction if needed
            reduced = False
            if usd > max_acceptable_usd:
                usd = max_acceptable_usd
                reduced = True
                log.info(f"[SIZING-REDUCE] Position reduced proportionally: {usd_before_limit:.2f} -> {usd:.2f} "
                         f"(for liquidity reasons, slippage limit {MAX_ENTRY_SLIPPAGE_PCT}% at liq={p['liq']:.0f})")

            if not isfinite(usd) or usd <= 0 or (not live_decision and usd < MIN_ENTRY_USD):
                self._record_buffered_scan_event(
                    p, "rejected", "PASS", f"SIZE_BELOW_MINIMUM: {usd:.2f} USD", arm)
                continue

            # RE-VERIFICATION after potential reduction
            slip = BASE_SLIP + 2 * usd / p["liq"]  # recalculate slip with possibly reduced usd
            slip_pct = slip * 100

            # DECISION: ACCEPT, REDUCE, or REJECT
            if slip_pct <= MAX_ENTRY_SLIPPAGE_PCT:
                decision = "ACCEPT"
                decision_detail = f"slippage {slip_pct:.2f}% <= limit {MAX_ENTRY_SLIPPAGE_PCT}%"
            elif reduced:
                # Position was already reduced; if still over limit after reduction, reject
                decision = "REJECT"
                decision_detail = f"even after the reduction {slip_pct:.2f}% > limit {MAX_ENTRY_SLIPPAGE_PCT}%, position rejected"
            else:
                # usd > max_acceptable_usd and not reduced (shouldn't happen, but safety)
                decision = "REJECT"
                decision_detail = f"slippage {slip_pct:.2f}% > limit {MAX_ENTRY_SLIPPAGE_PCT}%, position rejected"

            # Log detailed position sizing information
            log.info(f"[SIZING] BASE_TRADE_USD={traade_usd_base}, risk_mult={risk_mult:.4f}, "
                     f"alloc_mult={alloc_mult:.4f}, usd_before_limit={usd_before_limit:.2f}, "
                     f"MAX_POSITION_USD={max_pos}, usd={usd:.2f}, "
                     f"liq={p['liq']:.0f}, slip={slip:.4f} ({slip_pct:.2f}%), "
                     f"max_affordable_usd={max_acceptable_usd:.2f} (for slip<={MAX_ENTRY_SLIPPAGE_PCT}%), "
                     f"reduced={reduced}, decision={decision}")

            # Log decision with detailed reasoning
            log.info(f"[SIZING-{decision}] [{arm}] {p['name']}: {decision_detail} "
                     f"(risk x{risk_mult:.2f}, usd={usd:.2f}$, slippage {slip_pct:.2f}%, liquidity {p['liq']:,.0f})")

            if decision == "REJECT":
                self.done.add(key)
                continue
            # If ACCEPT or REDUCE (REDUCE is not a final decision - position size is reduced but we proceed)
            # Actually, after reduction we accept with smaller position - the decision logic above
            # handles this: if reduced and still over limit -> REJECT; if reduced and under limit -> ACCEPT
            # LIVE decision (live mode + an arm allowed into LIVE) never becomes
            # a PAPER position. The other arms and the off/quote modes play on paper.
            if not live_decision:
                sol_target = TRADE_SOL * (usd / TRADE_USD)
            if self.executor and LIVE_MODE != "off":
                chk = self.executor.check_entry(p["mint"], sol_target)
                log.info(f"[{arm}] Jupiter {p['name']}: {chk}")
                if not chk["ok"]:
                    if live_decision:
                        self._live_audit("BLOCKED", key, p, "jupiter_check_entry", check=str(chk))
                    if chk.get("retryable"):
                        if watch is not None:
                            watch["quote_retry_at"] = self.now() + 30
                        return
                    self.done.add(key)
                    continue
            entry = p["price"] * (1 + slip)
            position = dict(pool=pool, arm=arm, name=p["name"], mint=p["mint"], ref=p["price"],
                            entry=entry, qty=usd * (1 - FEE) / entry, peak=p["price"],
                            t0=self.now(), liq0=p["liq"], real=False, usd=usd, risk=risk_mult,
                            sol_target=sol_target,
                            mem=dict(liq=p["liq"], age=p["age"], pc_m5=p["pc_m5"], pc_h1=p["pc_h1"]))
            if live_decision:
                self._live_entry(key, p, position)
                continue
            if ml and ml.get("shadow_id"):
                hypothetical = min(base_usd * ml["proposed"], max_pos, cash, max_acceptable_usd)
                position["shadow_id"] = ml["shadow_id"]
                position["proposed_usd"] = hypothetical if hypothetical >= MIN_ENTRY_USD else 0.0
            if LIVE_MODE == "quote" and PAPER_TAKE_PROFIT_PCT > 0:
                position["paper_tp"] = PAPER_TAKE_PROFIT_PCT / 100
            if PHONE:
                position["phone_rules"] = dict(c)
            self.pos[key] = position
            self.done.add(key)
            self._record_ml_decision(self.pos[key], p)
            if not self._ledger_open_paper(self.pos[key]):
                # Without a ledger entry the position does not exist; the entry will be retried in the next cycle.
                del self.pos[key]
                self.done.discard(key)
                continue
            self._shadow_entry(self.pos[key], slip)
            log.info(f"[{arm}] ENTRY {p['name']} @ {p['price']:.3g} "
                     f"(risk x{risk_mult:.2f}, {usd:.2f}$, slippage {slip:.1%}, liquidity {p['liq']:,.0f})"
                     + (f" | PATTERN: extra slot {open_n + 1}/{MAX_OPEN_PER_ARM + PATTERN_EXTRA_SLOTS}"
                        if open_n >= MAX_OPEN_PER_ARM else ""))
        if nosig and not any(k.startswith(pool + "|") for k in self.pos):
            # The reason a token sits on the shortlist with no entry (visible in the scanner journal).
            return (f"NO_SIGNAL: m5={p.get('pc_m5', 0):+.1f}% h1={p.get('pc_h1', 0):+.1f}% "
                    f"buy/sell={p.get('buys', 0)}/{p.get('sells', 0)} buyers={p.get('buyers')}, "
                    f"{len(nosig)} arms without a signal")

    def _jupiter_adapter(self):
        """One shared JupiterQuoteAdapter instance (copy + shadow): the keyless limit is per
        organisation, so two separate limiters would double the real request rate."""
        if JupiterQuoteAdapter is None:
            return None
        with self._jup_adapter_lock:
            if self._copy_quote_client is None:
                self._copy_quote_client = JupiterQuoteAdapter()
            return self._copy_quote_client

    def _shadow_entry(self, pos, slip):
        """Fire-and-forget: a Jupiter quote next to the paper entry. Never blocks or raises."""
        try:
            if not SHADOW_ENABLED or JupiterQuoteAdapter is None:
                return
            wallet = getattr(self, "shadow_wallet", None)
            if wallet is not None and LIVE_MODE == "quote":
                wallet.submit(pos)
            if PHONE:
                return
            # One instance with copy trading: a shared limiter (the keyless limit is per organisation).
            adapter = self._jupiter_adapter()
            threading.Thread(
                target=shadow.record_entry_quote, name="shadow-entry", daemon=True,
                args=(adapter, pos.get("position_id"), pos["mint"], pos.get("arm"),
                      pos["sol_target"], slip * 100)).start()
        except Exception as e:
            log.debug(f"shadow: skipped ({e})")

    # --- LIVE entries
    def _live_audit(self, status, key, p, reason, **extra):
        """A durable trace of LIVE decisions: BLOCKED, WAIT, PENDING, FILLED, ABANDONED,
        NEEDS_REVIEW, EXIT_BLOCKED, EXIT_UNBLOCKED."""
        record = dict(ts=self.now(), status=status, key=key, arm=key.rsplit("|", 1)[-1],
                      mint=p.get("mint"), name=p.get("name"), reason=reason, **extra)
        level = log.error if status == "NEEDS_REVIEW" else log.warning
        level(f"[LIVE] {status} {record['arm']} {record['name']}: {reason}")
        if not self.persist:
            return
        if status == "NEEDS_REVIEW":
            _notify("needs_review", f"{key}:{reason}", "LIVE to check",
                    f"{record['name']}: {reason}")
        try:
            with open(LIVE_DECISIONS_FILE, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as e:
            log.error(f"[LIVE] I cannot save the decision audit: {e}")

    def _live_entry_blocker(self, pool, p, sol_target):
        """None when buying is allowed. Otherwise (status, reason): BLOCKED is final
        for this pool and arm, WAIT (transient) will be evaluated again."""
        if not live_gate.live_entries_allowed():
            return "BLOCKED", "l0_gate: " + live_gate.BLOCK_REASON
        if not self.executor:
            return "BLOCKED", "no_executor"
        if self._state_unreadable:
            return "BLOCKED", "state_unreadable"
        if not self._live_risk_ok():
            return "BLOCKED", "risk_limit_or_halt"
        if self.live_review:
            return "BLOCKED", "unresolved_live_review"
        real = [pos for pos in self.pos.values() if pos.get("real")]
        if any(pos.get("sell_unresolved") for pos in real):
            return "BLOCKED", "unresolved_live_sell"
        if self._live_open_count() >= LIVE_MAX_OPEN:
            return "WAIT", "live_max_open"
        same_pool = [pos for pos in real if pos.get("pool") == pool]
        if same_pool:
            return "BLOCKED", "pool_already_live"
        if not (sol_target <= MAX_POOL_EXPOSURE_SOL):
            return "BLOCKED", (f"pool_exposure: {sol_target:.4f} SOL > "
                               f"limit {MAX_POOL_EXPOSURE_SOL:.4f} SOL")
        exposure = sum(float(pos.get("sol_in", pos.get("sol_target", 0.0))) for pos in real)
        if not (exposure + sol_target <= MAX_GLOBAL_EXPOSURE_SOL):
            return "WAIT", (f"global_exposure: {exposure + sol_target:.4f} SOL > "
                            f"limit {MAX_GLOBAL_EXPOSURE_SOL:.4f} SOL")
        if not self._sol_ok(sol_target):
            return "WAIT", "sol_balance_insufficient_or_unreadable"
        if ai_advisor and not ai_advisor.allow(p):
            return "BLOCKED", "ai_veto"
        return None

    def _live_decide(self, status, key, p, reason, **extra):
        """Records a decision without a position; WAIT reports once per reason change."""
        if status == "WAIT":
            kind = reason.split(":", 1)[0]
            if self._live_wait_seen.get(key) == kind:
                return
            self._live_wait_seen[key] = kind
        else:
            self.done.add(key)
            self._live_wait_seen.pop(key, None)
        self._live_audit(status, key, p, reason, **extra)

    def _abandon_live_entry(self, position, reason):
        """The buy certainly did not happen, so the entry must not stay in the ledger as OPEN
        (after a restart it would block entries). The ledger itself refuses when the buy result is not certain."""
        if self.ledger is None:
            return
        self._fail_execution(position["position_id"], position.get("buy_exec_id"), reason)
        try:
            self.ledger.abandon_position(position["position_id"], reason)
        except LedgerError as e:
            log.error(f"[LIVE] the entry was not abandoned {position.get('name')} in the ledger: {e}")

    def _live_entry(self, key, p, position):
        """A LIVE position is created only after a successful buy. Never PAPER."""
        blocker = self._live_entry_blocker(position["pool"], p, position["sol_target"])
        if blocker:
            self._live_decide(blocker[0], key, p, blocker[1])
            return blocker[0]
        
        # Create LIVE position in ledger (OPEN state) and prepare BUY execution
        position_id = position.get("position_id") or new_position_id()
        position["position_id"] = position_id
        
        # Open position in ledger
        pos_open = PositionOpen(
            position_id=position_id,
            mode="LIVE",
            arm=position["arm"],
            mint=position["mint"],
            entry_ts=self.now(),
            trade_id=str(uuid.uuid4()),
            pool=position.get("pool"),
            name=position.get("name"),
            entry_price=position.get("entry"),
            qty=position.get("qty"),
            size_usd=position.get("usd"),
            size_sol=position.get("sol_target"),
            params=None,
            strategy_version_id=None,
            decision_id=position.get("decision_id"),
            link_confidence="exact" if position.get("decision_id") else "none",
            state=position,
        ).validated()
        
        if self.ledger is not None:
            try:
                self.ledger.open_position(pos_open)
            except LedgerError as e:
                log.error(f"[LIVE] the opening was not recorded {position.get('name')} in the ledger: {e}")
                self._live_decide("WAIT", key, p, "ledger_open_failed")
                return "WAIT"
        
        # Prepare BUY execution intent in ledger
        exec_id = str(uuid.uuid4())
        buy_intent = ExecutionIntent(
            exec_id=exec_id,
            side="BUY",
            blockhash="pending",  # will be updated after submit
            request_id=exec_id,  # sig is not known before sending; update_execution will append the real one
            sig=None,
            last_valid_block_height=None,
            router=None,
            slippage_bps=None,
            planned_sol_lamports=int(position["sol_target"] * 1e9),
            planned_token_amount=None,
        ).validated()
        
        if self.ledger is not None:
            try:
                prepare_result = self.ledger.prepare_execution(position_id, buy_intent)
                if not prepare_result.may_submit:
                    log.error(f"[LIVE] BUY intent already exists for {position_id}: {prepare_result.status}")
                    self._abandon_live_entry(position, "duplicate_buy_intent")
                    self._live_decide("WAIT", key, p, "duplicate_buy_intent")
                    return "WAIT"
            except LedgerError as e:
                log.error(f"[LIVE] the buy intent was not recorded {position.get('name')} in the ledger: {e}")
                self._abandon_live_entry(position, "ledger_prepare_failed")
                self._live_decide("WAIT", key, p, "ledger_prepare_failed")
                return "WAIT"
        
        # Store exec_id for later update
        position["buy_exec_id"] = exec_id
        
        # The intent goes to disk BEFORE sending; without this we do not buy.
        self.live_review[key] = dict(status="pending", since=self.now(), position=position,
                                     mint=position["mint"], name=position["name"])
        self.done.add(key)
        if not self._save():
            del self.live_review[key]
            self.done.discard(key)
            self._abandon_live_entry(position, "intent_not_persisted")
            self._live_decide("WAIT", key, p, "intent_not_persisted")
            return "WAIT"
        self._live_audit("PENDING", key, p, "buy_intent", sol=position["sol_target"])
        try:
            status, detail = self._live_buy(position, p)
        except Exception as e:  # an unknown result is never "nothing happened"
            log.exception("[LIVE] unexpected buy error")
            status, detail = "NEEDS_REVIEW", {"reason": "unexpected_error",
                                              "error_type": type(e).__name__}
        reason = detail.pop("reason", status.lower())
        if status == "NEEDS_REVIEW":
            self.live_review[key].update(status="needs_review", reason=reason, **detail)
            self._stage_demote(f"needs_review: {reason}")
            self._live_audit(status, key, p, reason, **detail)
        else:
            del self.live_review[key]
            if status == "FILLED":
                self.pos[key] = position
                self._live_audit(status, key, p, reason, **detail)
            else:
                self._abandon_live_entry(position, reason)
                if status == "WAIT":
                    self.done.discard(key)
                self._live_decide(status, key, p, reason, **detail)
        self._save()
        return status

    def _mark_interrupted_live_operations(self):
        """After a restart: an operation interrupted midway has an unknown result."""
        for key, item in self.live_review.items():
            if item.get("status") == "pending":
                item["status"] = "needs_review"
                item["reason"] = "interrupted_during_buy"
                self._live_audit("NEEDS_REVIEW", key, item, "interrupted_during_buy")
        for key, pos in self.pos.items():
            pending = pos.get("sell_unresolved")
            if pending and pending.get("status") == "pending":
                pending["status"] = "needs_review"
                self._live_audit("NEEDS_REVIEW", key, pos, "interrupted_during_sell")

    def _intel_for(self, mint):
        """Token features from the full RugCheck report (one request, 1 h cache).

        Only for recording decision features: the result does not affect the entry. No data = None.
        """
        if not mint:
            return None
        cached = self._holder_cache.get(mint)
        now = self.now()
        if cached is not None and now - cached[1] < 3600:
            return cached[0]
        j = get_json(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report",
                     headers={"X-API-Key": RUGCHECK_API_KEY} if RUGCHECK_API_KEY else None,
                     timeout=SAFE_HTTP_TIMEOUT, tries=1, silent=True)
        intel = token_intel.extract_intel(j, mint)
        if LIVE_MODE == "quote" and isinstance(j, dict):
            try:
                seen = self.now()
                values, sample = meme_wallets.snapshot(j, self._lab_owners.get(mint), seen)
                if sample[1]:
                    if len(self._lab_owners) >= 5000:
                        self._lab_owners.clear()
                    self._lab_owners[mint] = sample
                    intel["lab_ownership"] = dict(values, seen=seen)
            except (TypeError, ValueError, AttributeError):
                log.debug("PAPER holder snapshot unavailable")
        if len(self._holder_cache) > 5000:
            self._holder_cache.clear()
        self._holder_cache[mint] = (intel, now)
        return intel

    def _holders_for(self, mint):
        intel = self._intel_for(mint)
        return intel["holders"] if intel else None

    def _record_ml_decision(self, pos, pool):
        """Store decision-time features without affecting entry authorization."""
        if not record_decision or not features_from_pool:
            log.warning(f"ML capture disabled: {ML_IMPORT_ERROR or 'import unavailable'}")
            return
        try:
            if pool.get("_holders") is None:
                pool["_holders"] = self._holders_for(pool.get("mint") or pos.get("mint"))
            features = features_from_pool(pos["arm"], pool)
            if LIVE_MODE == "quote" and "gmgn" in SCAN_SOURCES:
                for key, value in gmgn.paper_features(pos["mint"]).items():
                    if features.get(key) is None:
                        features[key] = value
            ownership = {}
            if LIVE_MODE == "quote":
                cached = self._holder_cache.get(pos["mint"])
                if cached and cached[0]:
                    ownership = cached[0].get("lab_ownership") or {}
            pos["decision_id"] = record_decision(
                pos["mint"], features, ts=self.now()
            )
            if ML_LEARNER_SHADOW and pos.get("shadow_id"):
                try:
                    from ml.ml_base.strategy_learner import attach_decision
                    attach_decision(pos["mint"], pos["arm"], pos["decision_id"],
                                    shadow_id=pos["shadow_id"], actual_usd=pos["usd"],
                                    proposed_usd=pos["proposed_usd"])
                except Exception as e:
                    log.debug(f"[ML] attach_decision skipped: {e}")
            if TOKEN_INTEL_LOG:
                try:
                    token_intel.record_intel(pos["decision_id"], pos["mint"],
                                             self._intel_for(pos["mint"]) or token_intel.extract_intel(None, pos["mint"]),
                                             ts=self.now())
                except Exception as e:
                    log.warning(f"token_intel: {e}")
            if record_entry_audit and pool_condition:
                try:
                    _mv = manifest_version(pos["arm"]) if manifest_version else None
                    _manifest = get_manifest(pos["arm"]) if get_manifest else None
                    record_entry_audit(pos["decision_id"], {
                        "strategy": pos["arm"],
                        "strategy_version": _mv,
                        "strategy_manifest_id": (_manifest.strategy_id if _manifest is not None else pos["arm"]),
                        "pool_condition": pool_condition(features),
                        "market_regime": (regime_snapshot_for_audit(_fetch_sol_market_data(), now=self.now())
                                          if regime_snapshot_for_audit else None),
                        "decision_ts": self.now(),
                        "risk_multiplier": pos.get("risk"),
                        "position_usd": pos.get("usd"),
                        "entry_reference_price": pos.get("ref"),
                        "lab": pool.get("_lab") or {},
                        "lab_ownership": ownership,
                        "lab_pool": pos.get("pool"),
                        "lab_name": pos.get("name"),
                        "liquidity_usd": features.get("liquidity_usd"),
                        "signal_features": features,
                    })
                    if LIVE_MODE == "quote":
                        strategy_lab.paper_reaction.WAKE.set()
                    if record_strategy_manifest and _manifest is not None:
                        try:
                            record_strategy_manifest(_manifest)
                        except Exception:
                            pass
                    if record_strategy_signal and StrategySignal is not None:
                        try:
                            _sig = StrategySignal(
                                strategy_id=pos["arm"],
                                version=_mv if _mv is not None else 1,
                                asset=pos["pool"],
                                mint=pos["mint"],
                                pool=pos["pool"],
                                direction=SignalDirection.BUY,
                                timestamp=self.now(),
                                confidence=None,
                                reasons=["entry_signal"],
                                entry_levels={"price": pos.get("entry"), "ref": pos.get("ref")},
                                exit_levels={"tp": pos.get("paper_tp", ARMS[pos["arm"]]["tp"]),
                                             "sl": ARMS[pos["arm"]].get("sl"),
                                             "trail": ARMS[pos["arm"]].get("trail")},
                                recommended_risk=pos.get("risk"),
                                snapshot_id=None,
                                metadata={"decision_id": pos.get("decision_id")},
                            )
                            record_strategy_signal(_sig)
                        except Exception:
                            pass
                except Exception as e:
                    log.warning(f"paper entry autopsy not recorded for {pos.get('name')}: {e}")
            try:
                from ml.ml_base.shadow import on_paper_decision
                _regime_snap = (regime_snapshot_for_audit(_fetch_sol_market_data(), now=self.now())
                                if regime_snapshot_for_audit else None)
                _regime_label = None
                if _regime_snap is not None:
                    _regime_label = getattr(_regime_snap, "regime", None) or str(_regime_snap)
                prediction = on_paper_decision(pos["decision_id"], features, regime=_regime_label)
                if prediction:
                    pos["shadow_prediction"] = float(prediction["estimated_net_return_pct"])
            except Exception as e:
                log.warning(f"ML shadow prediction skipped for {pos.get('name')}: {e}")
        except Exception as e:
            log.warning(f"ML snapshot not recorded for {pos.get('name')}: {e}")

    # --- managing the paper position
    def _manage_pool(self, pool, p):
        """An error in one position (e.g. a ledger write) must not stop the others."""
        for key in [k for k, v in self.pos.items() if v["pool"] == pool]:
            try:
                self._manage(key, p)
            except Exception:
                log.exception(f"[POSITIONS] position handling error {key}; I will retry in the next cycle")

    def _manage(self, key, p):
        """Manages a paper position: target, stop, trailing, time or liquidity."""
        pos = self.pos[key]
        if pos.get("real"):          # real positions are handled by live_tick on Jupiter quotes
            return
        price = (p or {}).get("price") or 0
        if not isfinite(price) or price <= 0:
            pos["awaiting_price"] = True
            pos["wait_reason"] = "missing_price"
            self._close_without_price(key, pos)
            return
        if price > pos["ref"] * MAX_EXIT_JUMP:   # shortcut: we skip the tick, the position waits for a sensible price
            pos["awaiting_price"] = True
            pos["wait_reason"] = "price_jump"
            log.warning(f"[PAPER] rejected tick {pos['name']}: {price:.3g} > {MAX_EXIT_JUMP}x entries")
            self._close_without_price(key, pos)
            return
        self._no_price_since.pop(key, None)
        pos.pop("awaiting_price", None)
        pos.pop("wait_reason", None)
        pos["last_price"] = price
        # Our own price trail for the dashboard chart, when GeckoTerminal returns 429.
        trail = pos.setdefault("trail", [])
        # with a 2 s cycle the same price comes back many times; we save changes and a point every 30 s
        if not trail or trail[-1][1] != price or self.now() - trail[-1][0] >= 30:
            trail.append([int(self.now()), price])
        del trail[:-600]
        pos["peak"] = max(pos["peak"], price)
        held = (self.now() - pos["t0"]) / 60
        arm = pos.get("phone_rules") or ARMS[pos["arm"]]
        # SL and TP from the actual entry price (with slippage), like LIVE from sol_in.
        target = pos["entry"] * (1 + pos.get("paper_tp", arm["tp"]))
        reason = None
        # time limit at the end: a drop below the stop should be counted as the stop, not "time"
        if p["liq"] > 0 and p["liq"] < pos["liq0"] * 0.5:
            reason = "liq-collapse"
        elif price <= pos["entry"] * (1 - arm["sl"]):
            reason = "stop"
        elif (pos["peak"] >= target
              and price <= pos["peak"] * (1 - arm["trail"])):
            # trailing stop may fire even while price is still above the TP level
            reason = "trailing"
        elif price >= target:
            # TP means an actual exit once observed, not just permission to trail.
            reason = "target"
        elif held >= arm["max_min"]:
            reason = "time"
        if reason:
            self._close_position(key, pos, p, reason, held)

    def _close_without_price(self, key, pos):
        """Closes the position after the deadline, as soon as its token from NO_PRICE_CLOSE_MIN has no price.

        Without a market there is nobody to sell to, so the result is almost a full loss (liquidity 0).
        shortcut: when the bot tracks only dead pools, we wait; is enough as long as the scan keeps adding new ones.
        """
        now = self.now()
        if not self._prices_alive:                  # a failure of the whole source is not the token fault
            self._no_price_since.pop(key, None)
            return
        since = self._no_price_since.setdefault(key, now)
        held = (now - pos["t0"]) / 60
        if held < ARMS[pos["arm"]]["max_min"] or now - since < NO_PRICE_CLOSE_MIN * 60:
            return
        price = min(pos.get("last_price") or pos["ref"], pos["ref"])
        self._no_price_since.pop(key, None)
        self._close_position(key, pos, {"price": price, "liq": 0, "liq_reported": True}, "no-data", held)

    def _close_position(self, key, pos, p, reason, held):
        """Records the paper result and removes the position. p may be None after a restart."""
        pct = None
        if pos.get("real"):
            # a real position already has an entry in dex_live_trades.csv (or was
            # closed as no-tokens) - we do not mix it into the paper statistics
            log.info(f"[LIVE] closed {pos['name']} ({reason})")
            sol_in = pos.get("sol_in", TRADE_SOL) or TRADE_SOL
            if pos.get("pnl_sol") is not None:
                pct = pos["pnl_sol"] / sol_in * 100
        elif p and isfinite(p.get("price") or 0) and p.get("price", 0) > 0:
            size_usd = TRADE_USD if pos.get("usd") is None else pos["usd"]
            if size_usd <= 0:
                if self.ledger is not None:
                    self.ledger.abandon_position(pos["position_id"], "zero_size")
                self.pos.pop(key)
                self._save()
                return
            price = p["price"]
            observed_liq = p.get("liq") or 0
            initial_liq = pos.get("liq0") or 0
            if isfinite(observed_liq) and observed_liq > 0:
                liq, liq_source = observed_liq, "exit"
            elif observed_liq == 0 and p.get("liq_reported"):
                liq, liq_source = 1, "reported_zero"
            elif isfinite(initial_liq) and initial_liq > 0:
                liq, liq_source = initial_liq, "entry"
            else:
                liq, liq_source = 1, "floor"
            # cap: a bad price tick must not push exit price below 0 (loss > stake)
            raw_slip = BASE_SLIP + 2 * pos["qty"] * price / max(liq, 1)
            slip = min(raw_slip, 0.99)
            exit_p = price * (1 - slip) * ((1 - RUG_PENALTY) if reason == "liq-collapse" else 1)
            pnl = pos["qty"] * exit_p * (1 - FEE) - size_usd
            sl_price = (pos.get("entry") or 0) * (1 - ARMS[pos["arm"]]["sl"])
            if exit_p < sl_price:
                log.info(f"[GAP] {pos['name']} ({reason}): SL {sl_price:.6g}, price {price:.6g}, "
                         f"exit {exit_p:.6g}, {(exit_p / sl_price - 1) * 100:+.1f}% relative to SL")
            row = dict(position_id=pos.get("position_id"), ts=int(self.now()), arm=pos["arm"], name=pos["name"], mint=pos["mint"],
                       pool=pos.get("pool"),
                       entry_ts=int(pos.get("t0") or self.now()),
                       entry_price=pos.get("entry"),
                       exit_price=exit_p,
                       qty=pos.get("qty"),
                       usd=size_usd,
                       pnl_usd=round(pnl, 4), pnl_pct=round(pnl / size_usd * 100, 2),
                       reason=reason, hold_min=round(held, 1))
            if not self._write_trade(row):
                self.pos.pop(key)
                self._save()
                return
            if self.persist:
                try:
                    price_trail.save_trail(TRAILS_FILE, row.get("position_id"), pos.get("trail"))
                except OSError as e:           # the chart is an add-on: it does not block the close
                    log.warning(f"price trail {pos.get('name')} not saved: {e}")
            pct = row["pnl_pct"]
            log.info(f"[{pos['arm']}] EXIT {pos['name']} ({reason}) {row['pnl_pct']:+.1f}%")
        else:
            pos["awaiting_price"] = True
            self._save()
            return
        if memory and pct is not None:
            mc = pos.get("mem") or {}
            try:
                memory.record(pos["arm"], mc.get("liq", pos.get("liq0")), mc.get("age", 0),
                              mc.get("pc_m5", 0), pct, reason, held,
                              pos.get("name"), pos.get("mint"))
                if pct < 0:
                    memory.cooldown(pos["arm"], mc.get("liq", pos.get("liq0")), mc.get("age", 0),
                                    mc.get("pc_m5", 0), 30)
            except Exception as e:
                log.warning(f"memory: I did not save the result {pos.get('name')}: {e}")
        if not pos.get("real") and pct is not None and pos.get("decision_id"):
            try:
                label_outcome(pos["decision_id"], pct, reason)
            except Exception as e:
                log.warning(f"ML outcome not recorded for {pos.get('name')}: {e}")
            else:
                if record_exit_audit:
                    try:
                        exit_price = (p or {}).get("price")
                        exit_liq = (p or {}).get("liq")
                        record_exit_audit(pos["decision_id"], {
                            "exit_reason": reason,
                            "hold_min": round(held, 1),
                            "net_return_pct": pct,
                            "observed_exit_price": exit_price,
                            "observed_liquidity_usd": exit_liq,
                            "modeled_slippage_pct": slip * 100,
                            "raw_slippage_pct": raw_slip * 100,
                            "rug_penalty_pct": RUG_PENALTY * 100 if reason == "liq-collapse" else 0,
                            "liquidity_source": liq_source,
                            "liquidity_used_usd": max(liq, 1),
                            "liquidity_age_sec": (max(0, held * 60) if liq_source == "entry" else
                                                  max(0, self.now() - p["liq_received_at"])
                                                  if p.get("liq_received_at") else None),
                            "exit_delay_sec": max(0, (held - ARMS[pos["arm"]]["max_min"]) * 60),
                        })
                    except Exception as e:
                        log.warning(f"paper exit autopsy not recorded for {pos.get('name')}: {e}")
                if ML_LEARNER_SHADOW:
                    try:
                        from ml.ml_base.strategy_learner import label_shadow
                        label_shadow(pos.get("mint"), pos["arm"], row["pnl_usd"], row["pnl_pct"],
                                     decision_id=pos["decision_id"])
                    except Exception as e:
                        log.debug(f"learner shadow label skipped: {e}")
                try:
                    from ml.ml_base.shadow import on_paper_outcome
                    on_paper_outcome(pos["decision_id"])
                except Exception as e:
                    log.warning(f"ML candidate training was not queued: {e}")
        self.pos.pop(key, None)
        try:
            if memory is not None:
                memory.sync_outbox()
        except Exception:
            pass
        self._save()

    # --- real transactions
    def _live_open_count(self):
        return sum(1 for v in list(self.pos.values()) if v.get("real"))   # list(): also called by the copy thread

    def _live_risk_ok(self):
        """Return True when no hard live-loss limit blocks a new real entry."""
        return (not self.recovery_required and not self.halted
                and not self._hard_limit_breached())

    def authorize_copy_trade(self, proposal, mode="PAPER"):
        """Central Risk Engine gate for Copy Trading proposals.

        This is the ONLY authorisation path for copy entries/exits.  It reuses
        the existing Engine limits and never raises them.  Missing or unknown
        data is a rejection, never an approval.
        """
        p = dict(proposal or {})
        reasons = []
        mode = str(mode or "PAPER").upper()
        if mode != "PAPER":
            # Stage 3: no real copy execution; LIVE stays explicitly disabled.
            return {"approved": False, "reason_codes": ["LIVE_DISABLED"],
                    "mode": mode, "scope": "copy"}
        if self.recovery_required or self.halted:
            reasons.extend(sorted(self.halt_reasons.copy()) or ["HALTED"])
        reasons.extend(sorted(self._current_hard_limit_reasons()))
        try:
            amount_sol = float(p.get("amount_sol"))
        except (TypeError, ValueError):
            amount_sol = 0.0
            reasons.append("INVALID_AMOUNT")
        if not isfinite(amount_sol) or amount_sol <= 0:
            reasons.append("INVALID_AMOUNT")
        selling = p.get("input_mint") == p.get("token") and p.get("output_mint") == SOL_MINT
        if not selling and (p.get("input_mint") != SOL_MINT or p.get("output_mint") != p.get("token")):
            reasons.append("MINT_MISMATCH")
        open_paper, exposure_sol = 0, 0.0
        if not selling:
            if amount_sol > TRADE_SOL * MAX_RISK_MULT:
                reasons.append("MAX_ORDER_SIZE")
            try:
                positions = self._copy_paper_positions.positions(sizing_only=True)
                open_paper = len(positions)
                exposure_sol = sum(int(v["qty_raw"]) * float(v["avg_entry_sol"]) for v in positions)
                if not isfinite(exposure_sol) or exposure_sol < 0:
                    raise ValueError("invalid exposure")
                if any(v["mint"] == p["token"] for v in positions):
                    reasons.append("EXISTING_TOKEN_POSITION")
            except Exception:
                reasons.append("PAPER_EXPOSURE_UNAVAILABLE")
            if open_paper >= COPY_MAX_OPEN_POSITIONS:
                reasons.append("MAX_OPEN_COPY_POSITIONS")
            if exposure_sol + amount_sol > COPY_MAX_TOTAL_EXPOSURE_SOL + 1e-12:
                reasons.append("MAX_TOTAL_COPY_EXPOSURE")
        try:
            impact = float(p.get("price_impact_pct") or 0.0)
        except (TypeError, ValueError):
            impact = float("inf")
        if abs(impact) > COPY_MAX_PRICE_IMPACT_PCT:
            reasons.append("MAX_PRICE_IMPACT")
        try:
            age_ms = float(p.get("quote_age_ms") or 0)
        except (TypeError, ValueError):
            age_ms = float("inf")
        if age_ms > COPY_MAX_QUOTE_AGE_SEC * 1000:
            reasons.append("MAX_QUOTE_AGE")
        return {
            "approved": not reasons,
            "reason_codes": sorted(set(reasons)),
            "mode": mode, "scope": "copy",
            "limits": {
                "amount_sol": amount_sol,
                "open_paper": open_paper,
                "max_open": COPY_MAX_OPEN_POSITIONS,
                "exposure_sol": exposure_sol,
                "max_exposure_sol": COPY_MAX_TOTAL_EXPOSURE_SOL,
                "reserve_sol": COPY_MIN_SOL_RESERVE,
                "initial_cash_sol": COPY_MAX_TOTAL_EXPOSURE_SOL + COPY_MIN_SOL_RESERVE,
                "max_price_impact_pct": COPY_MAX_PRICE_IMPACT_PCT,
                "max_quote_age_sec": COPY_MAX_QUOTE_AGE_SEC,
            },
        }

    def _is_live_arm(self, arm):
        return (arm == LIVE_ARM) if LIVE_ARM else (arm == self.champion())

    def _sol_ok(self, amount=None):
        """Whether the wallet has SOL for a position + fee buffer (60 s cache)."""
        need = (amount if amount is not None else TRADE_SOL) + LIVE_MIN_SOL
        now = time.time()
        if (self._sol_cache and now - self._sol_cache[0] < 60
                and abs(self._sol_cache[1] - need) < 1e-12):
            return self._sol_cache[2]
        try:
            ok = self.executor.sol_balance() / 1e9 >= need
        except Exception as e:
            log.error(f"[LIVE] I cannot check the SOL balance: {e}")
            ok = False
        self._sol_cache = (now, need, ok)
        return ok

    def _arm_stats(self, arm):
        """Return (n, avg, median, win_rate, worst) for an arm's last WINDOW trades."""
        t = [x["pnl_pct"] for x in self.trades if x["arm"] == arm][-WINDOW:]
        if not t:
            return 0, 0.0, 0.0, 0.0, 0.0
        return (len(t), statistics.mean(t), statistics.median(t),
                sum(1 for x in t if x > 0) / len(t), min(t))

    def champion(self):
        """Returns the arm with the highest average, if it has at least MIN_N trades."""
        champ, best = None, 0
        for arm in ARMS:
            n, avg, med, _win, _worst = self._arm_stats(arm)
            if n >= MIN_N and avg > best and med > -5:
                champ, best = arm, avg
        return champ

    def _live_buy(self, pos, p):
        """Buys once, without retrying. Fills in ``pos`` only after a successful buy.

        Returns (status, details): FILLED, BLOCKED, WAIT (nothing sent),
        ABANDONED (confirmed failure) or NEEDS_REVIEW (unknown result).
        """
        if not live_gate.live_entries_allowed():
            return "BLOCKED", {"reason": "l0_gate: " + live_gate.BLOCK_REASON}
        ex = self.executor
        amount = pos.get("sol_target", TRADE_SOL)
        position_id = pos.get("position_id")
        buy_exec_id = pos.get("buy_exec_id")
        
        try:
            before = ex.token_balance(p["mint"])      # how many tokens there were before the buy
        except Exception as e:
            self._record_execution("buy", pos, {}, "pre_balance_unavailable",
                                   error_type=type(e).__name__)
            self._fail_execution(position_id, buy_exec_id, e)
            log.error(f"[LIVE] I cannot check the balance before the buy ({p['name']}): {e}")
            return "WAIT", {"reason": "pre_balance_unavailable"}
        try:
            res = ex.buy_sol(p["mint"], amount)
            pos.update(real=True, real_qty=int(res["out_amount"]),
                       sol_in=res["in_amount"] / 1e9, sol_value=res["in_amount"] / 1e9, sol_peak=0.0,
                       live_sig=res["sig"], live_router=res.get("router"),
                       live_fee_bps=res.get("fee_bps"),
                       live_entry_execution=self._execution_fields(res))
            self._record_execution("buy", pos, res, "confirmed")
            self._sol_cache = None
            log.warning(f"[LIVE] BUY {p['name']} for {pos['sol_in']:.4f} SOL | {res['sig']}")
            
            # Update BUY execution in ledger
            if self.ledger and buy_exec_id:
                try:
                    self.ledger.update_execution(buy_exec_id, ExecutionResult(
                        status="confirmed",
                        sig=res["sig"],
                        router=res.get("router"),
                        sol_lamports=res["in_amount"],
                        token_amount=res["out_amount"],
                        evidence=None,
                    ).validated())
                except Exception as e:
                    log.warning(f"[LIVE] BUY execution was not updated in the ledger: {e}")
            
            # Update position in ledger with real data
            if self.ledger and position_id:
                try:
                    self.ledger.update_open_position(PositionOpen(
                        position_id=position_id,
                        mode="LIVE",
                        arm=pos["arm"],
                        mint=pos["mint"],
                        entry_ts=pos.get("t0", self.now()),
                        trade_id=None,
                        pool=pos.get("pool"),
                        name=pos.get("name"),
                        entry_price=pos.get("entry"),
                        qty=pos.get("qty"),
                        size_usd=pos.get("usd"),
                        size_sol=pos.get("sol_target"),
                        params=None,
                        strategy_version_id=None,
                        decision_id=pos.get("decision_id"),
                        link_confidence="exact" if pos.get("decision_id") else "none",
                        state=pos,
                    ).validated())
                except Exception as e:
                    log.warning(f"[LIVE] LIVE position was not updated in the ledger: {e}")
            
            return "FILLED", {"reason": "confirmed", "sig": res["sig"]}
        except Exception as e:
            outcome = getattr(e, "outcome", "unknown")
            error = type(e).__name__
            log.error(f"[LIVE] buy failed ({p['name']}): {e}")
            if outcome in ("not_sent", "onchain_failed"):
                self._record_execution("buy", pos, {}, outcome, error_type=error)
                self._fail_execution(position_id, buy_exec_id, e)
                return "ABANDONED", {"reason": outcome, "error_type": error}
            time.sleep(2)
            # The balance is only a hint for the operator: it proves neither failure
            # (late confirmation), nor the membership of tokens in this sample.
            try:
                delta = str(ex.token_balance(p["mint"]) - before)
            except Exception as e2:
                log.error(f"[LIVE] I cannot check the balance after the error: {e2}")
                delta = None
            self._record_execution("buy", pos, {}, "ambiguous", error_type=error)
            if self.ledger and buy_exec_id:
                try:
                    self.ledger.update_execution(buy_exec_id, ExecutionResult(
                        status="unknown", evidence={"type": "ambiguous", "error": str(e)}
                    ).validated())
                except Exception:
                    pass
            return "NEEDS_REVIEW", {"reason": "ambiguous_buy", "error_type": error,
                                    "token_balance_delta": delta}

    def _exit_fee_ok(self, key, pos):
        """Whether there is enough to pay for the sale. Without SOL we do not try; we check
        again every LIVE_EXIT_RECHECK_SEC and we resume after the top-up."""
        blocked = pos.get("exit_blocked")
        now = self.now()
        if blocked and now < blocked.get("next_check", 0):
            return False
        try:
            reason = (None if self.executor.sol_balance() / 1e9 >= LIVE_MIN_EXIT_SOL
                      else "insufficient_fee_balance")
        except Exception:
            reason = "balance_unreadable"
        if reason is None:
            if pos.pop("exit_blocked", None):
                self._live_audit("EXIT_UNBLOCKED", key, pos, "fee_balance_ok")
            return True
        if not blocked or blocked.get("reason") != reason:
            self._live_audit("EXIT_BLOCKED", key, pos, reason, required_sol=LIVE_MIN_EXIT_SOL)
        pos["exit_blocked"] = {"reason": reason, "next_check": now + LIVE_EXIT_RECHECK_SEC}
        return False

    def _sell_needs_review(self, key, pos, why, **extra):
        state = pos.setdefault("sell_unresolved", {"since": self.now()})
        first = state.get("status") != "needs_review" or state.get("why") != why
        state.update(status="needs_review", why=why, **extra)
        if first:
            self._live_audit("NEEDS_REVIEW", key, pos, why, **extra)

    def _ledger_close_live(self, position_id, closed):
        """Closes a LIVE position in the ledger. False = it failed (for manual review)."""
        if not (self.ledger and position_id):
            return True
        try:
            self.ledger.mark_closing(position_id)
            self.ledger.close_position(closed.validated())
            return True
        except Exception as e:
            log.error(f"[LIVE] the position was not closed {position_id} in the ledger: {e}")
            return False

    def _fail_execution(self, position_id, exec_id, error):
        """Closes a failed BUY/SELL intent in the ledger, otherwise a retry is blocked."""
        if not (self.ledger and position_id and exec_id):
            return
        try:
            self.ledger.update_execution(exec_id, ExecutionResult(
                status="failed", evidence={"type": "onchain_error", "error": str(error)}
            ).validated())
        except Exception as e:
            log.warning(f"[LIVE] the failed SELL was not closed in the ledger: {e}")

    def _live_sell(self, pos, reason):
        """Sells and returns (sol_out, pnl_sol). None = the sale did not succeed."""
        ex = self.executor
        key = f"{pos.get('pool')}|{pos.get('arm')}"
        position_id = pos.get("position_id")
        
        if pos.get("sell_unresolved"):
            return None     # the previous sale has an unknown result: no retrying
        if not self._exit_fee_ok(key, pos):
            return None
        sol_before, submitted, ledger_review = None, False, False
        try:
            sol_before = ex.sol_balance()
        except Exception:
            sol_before = None
        try:
            bal = ex.token_balance(pos["mint"])
            if bal <= 0:
                log.error(f"[LIVE] {pos['name']}: no tokens to sell")
                return None
            # we do not sell more than we bought (protects any other funds in the wallet)
            qty = min(int(pos.get("real_qty") or bal), bal)
            if qty <= 0:
                return None
            tries = int(pos.get("sell_tries", 0))
            pos["sell_tries"] = tries + 1
            slip = min(200 * 2 ** tries, MAX_EXIT_SLIPPAGE_BPS) if tries else None
            
            # Prepare SELL execution intent in ledger
            sell_exec_id = str(uuid.uuid4())
            sell_intent = ExecutionIntent(
                exec_id=sell_exec_id,
                side="SELL",
                blockhash="pending",
                request_id=sell_exec_id,  # update_execution will append the real sig (a placeholder caused a conflict)
                sig=None,
                last_valid_block_height=None,
                router=None,
                slippage_bps=slip,
                planned_sol_lamports=None,
                planned_token_amount=qty,
            ).validated()
            
            if self.ledger and position_id:
                try:
                    # Mark position as CLOSING
                    self.ledger.mark_closing(position_id)
                    # Prepare SELL execution
                    prepare_result = self.ledger.prepare_execution(position_id, sell_intent)
                    if not prepare_result.may_submit:
                        log.error(f"[LIVE] SELL intent already exists for {position_id}: {prepare_result.status}")
                        return None
                except LedgerError as e:
                    log.error(f"[LIVE] the sell intent was not saved {pos['name']} in the ledger: {e}")
                    return None
            
            # The intent to disk BEFORE sending: after a crash we do not guess and do not retry.
            pos["sell_unresolved"] = {"status": "pending", "since": self.now(),
                                      "reason": reason, "qty": str(qty), "sell_exec_id": sell_exec_id}
            if not self._save():
                del pos["sell_unresolved"]
                self._fail_execution(position_id, sell_exec_id, "intent not persisted, nothing sent")
                log.error(f"[LIVE] {pos['name']}: I cannot save the sell intent, I am not sending")
                return None
            submitted = True
            res = ex.sell_all(pos["mint"], qty, slippage_bps=slip)
            got = res["out_amount"] / 1e9
            pnl = got - pos.get("sol_in", TRADE_SOL)
            pos["pnl_sol"] = pnl
            
            # Update SELL execution in ledger
            if self.ledger and position_id and sell_exec_id:
                try:
                    self.ledger.update_execution(sell_exec_id, ExecutionResult(
                        status="confirmed",
                        sig=res["sig"],
                        router=res.get("router"),
                        sol_lamports=res["out_amount"],
                        token_amount=qty,
                        evidence=None,
                    ).validated())
                except Exception as e:
                    log.warning(f"[LIVE] SELL execution was not updated in the ledger: {e}")
            
            # Close position in ledger
            if self.ledger and position_id:
                try:
                    closed = TradeClosed(
                        position_id=position_id,
                        exit_ts=self.now(),
                        reason=reason,
                        exit_price=None,
                        pnl_usd=None,
                        pnl_pct=None,
                        pnl_sol=pnl,
                        hold_min=(self.now() - pos.get("t0", self.now())) / 60,
                        exit_context={"sig": res["sig"], "router": res.get("router"), "slippage_bps": slip},
                        writeoff_evidence=None,
                    ).validated()
                    self.ledger.close_position(closed)
                except Exception as e:      # the sale already went on-chain: it must not be undone or lost
                    log.error(f"[LIVE] the position was not closed {pos['name']} in the ledger: {e}")
                    self._sell_needs_review(key, pos, "ledger_close_failed")
                    ledger_review = True
            
            # Remove _write_live call - now using ledger
            self._record_execution("sell", pos, res, "confirmed", reason=reason)
            self.live_net += pnl
            if pnl < 0:
                self.day_loss += -pnl
            log.warning(f"[LIVE] SELL {pos['name']} ({reason}) {pnl:+.4f} SOL | "
                        f"total net {self.live_net:+.4f} SOL | {res['sig']}")
            if self.live_net <= -MAX_LIVE_LOSS_SOL:
                log.error("[LIVE] loss limit reached, new real entries disabled")
                _notify("kill_switch", f"{self.now() // 86400:.0f}", "LIVE: loss limit",
                        f"Total result {self.live_net:+.4f} SOL, new entries disabled")
            pos["_live_sold"] = True
            if self.persist:
                _notify("position_closed", res["sig"], "LIVE: position closed",
                        f"{pos['name']} ({reason}) {pnl:+.4f} SOL")
            self._stage_trade(slip is None)   # clean = sell on the first try, without escalating slippage
            if ledger_review:
                self._save()
                return None        # the position stays with a flag for manual review, it does not vanish silently
            del pos["sell_unresolved"]
            return got, pnl
        except Exception as e:
            self._record_execution("sell", pos, {}, "ambiguous_or_failed",
                                   error_type=type(e).__name__, reason=reason)
            log.error(f"[LIVE] sale failed ({pos['name']}): {e}")
            self._stage_trade(False)
            if submitted and getattr(e, "outcome", "unknown") != "not_sent":
                self._stage_demote("sale failed or ambiguous")
            if not submitted:
                return None
            if getattr(e, "outcome", "unknown") in ("not_sent", "onchain_failed"):
                pos.pop("sell_unresolved", None)     # proven: can be retried
                self._fail_execution(position_id, sell_exec_id, e)
                self._save()
                return None
            # The sale may have landed on-chain despite the client error: if the tokens are already
            # there is none, we settle based on the SOL balance difference instead of a full loss.
            try:
                bal_after = ex.token_balance(pos["mint"])
            except Exception:
                bal_after = None
            if bal_after is not None and bal_after <= 0:
                got = None
                if sol_before is not None:
                    try:
                        got = (ex.sol_balance() - sol_before) / 1e9
                    except Exception:
                        got = None
                if got is not None and got > 0:
                    pnl = got - pos.get("sol_in", TRADE_SOL)
                    closed = TradeClosed(
                        position_id=position_id,
                        exit_ts=self.now(),
                        reason=reason,
                        exit_price=None,
                        pnl_usd=None,
                        pnl_pct=None,
                        pnl_sol=pnl,
                        hold_min=(self.now() - pos.get("t0", self.now())) / 60,
                        exit_context={"reconciled_from_balance": True},
                        writeoff_evidence=None,
                    )
                    # The ledger will not confirm a sale without a signature: then the close
                    # it refuses and a manual check remains, not a half state.
                    if self._ledger_close_live(position_id, closed):
                        pos["pnl_sol"] = pnl
                        pos["_live_sold"] = True
                        self.live_net += pnl
                        if pnl < 0:
                            self.day_loss += -pnl
                        self._sol_cache = None
                        log.warning(f"[LIVE] sale settled by balance {got:+.4f} SOL (client error)")
                        pos.pop("sell_unresolved", None)
                        return got, pnl
            self._sell_needs_review(key, pos, "ambiguous_sell", error_type=type(e).__name__)
            self._save()
            return None

    @staticmethod
    def _execution_fields(res):
        return {k: res.get(k) for k in (
            "via", "quote_in_amount", "quote_out_amount", "execution_actual",
            "execution_ms", "output_delta_pct",
        )}

    @staticmethod
    def _record_execution(side, pos, res, outcome, **extra):
        if not record_execution:
            return
        try:
            record_execution({
                "side": side, "outcome": outcome, "arm": pos.get("arm"),
                "name": pos.get("name"), "mint": pos.get("mint"),
                "signature": res.get("sig"), "entry_signature": pos.get("live_sig"),
                "router": res.get("router"),
                "via": res.get("via"), "fee_bps": res.get("fee_bps"),
                "price_impact_pct": res.get("impact_pct"),
                "input_amount": res.get("in_amount"),
                "output_amount": res.get("out_amount"),
                "quote_input_amount": res.get("quote_in_amount"),
                "quote_output_amount": res.get("quote_out_amount"),
                "execution_actual": res.get("execution_actual"),
                "execution_ms": res.get("execution_ms"),
                "output_delta_pct": res.get("output_delta_pct"),
                **extra,
            })
        except Exception as e:
            log.warning(f"execution telemetry failed: {e}")

    def _live_missing(self, key, pos):
        """The tokens disappeared from the wallet (a manual sale / rug / bad mint)."""
        position_id = pos.get("position_id")
        
        if pos.get("sell_unresolved"):
            # Most likely they disappeared because of this sale: a 100% loss must not be invented.
            self._sell_needs_review(key, pos, "tokens_gone_after_unresolved_sell")
            return
        # A single zero reading (RPC behind, a fresh buy) is not proof of a loss: we book only when,
        # when the balance 0 lasts MISSING_RECHECK_SEC (next live_tick), without blocking the loop.
        since = pos.setdefault("missing_since", self.now())
        if self.now() - since < MISSING_RECHECK_SEC:
            return
        log.error(f"[LIVE] {pos['name']}: the tokens disappeared from the wallet, closing as a loss")
        sol_in = pos.get("sol_in", TRADE_SOL) or TRADE_SOL
        # We book a loss only when the position was not already settled as a successful sale.
        if not pos.get("_live_sold"):
            closed = TradeClosed(
                position_id=position_id,
                exit_ts=self.now(),
                reason="no-tokens",
                exit_price=None,
                pnl_usd=None,
                pnl_pct=None,
                pnl_sol=-sol_in,
                hold_min=(self.now() - pos.get("t0", self.now())) / 60,
                exit_context={},
                writeoff_evidence={"type": "tokens_missing", "note": "manual_sale_or_rug"},
            )
            if not self._ledger_close_live(position_id, closed):
                # We do not pretend the book is closed: the position waits for a human.
                self._sell_needs_review(key, pos, "ledger_close_failed")
                self._save()
                return
            self.live_net -= sol_in
            if sol_in > 0:
                self.day_loss += sol_in

        self._close_position(key, pos, self.watch.get(pos["pool"], {}).get("p"),
                             "no-tokens", (self.now() - pos["t0"]) / 60)

    def reconcile(self):
        """After a restart: reconciles the state with the actual wallet balance."""
        for key, item in self.live_review.items():
            log.error(f"[LIVE] for manual review (buy): {key} {item.get('name')} "
                      f"- {item.get('reason')}")
        for key, pos in self.pos.items():
            if pos.get("sell_unresolved"):
                log.error(f"[LIVE] for manual review (sell): {key} {pos.get('name')}")
        if LIVE_MODE != "live" or not self.executor:
            if any(p.get("real") for p in self.pos.values()):
                log.warning("[LIVE] open real positions, but LIVE_MODE != \"live\" - "
                            "are not managed or closed. Set LIVE_MODE=live, to close them.")
            return
        for key, pos in list(self.pos.items()):
            if not pos.get("real"):
                continue
            try:
                bal = self.executor.token_balance(pos["mint"])
            except Exception as e:
                log.error(f"[LIVE] reconcile {pos['name']}: {e}")
                continue
            if bal <= 0:
                self._live_missing(key, pos)
                continue
            pos["real_qty"] = min(int(pos.get("real_qty") or bal), bal)
            log.warning(f"[LIVE] resumed {pos['name']}: {pos['real_qty']} (raw), "
                        f"entry {pos.get('sol_in')} SOL")
        try:
            if memory is not None:
                memory.sync_outbox()
        except Exception:
            pass
        self._save()

    def _manage_live(self, key, pos):
        """Manages a real position on a real, executable Jupiter quote."""
        ex = self.executor
        try:
            bal = ex.token_balance(pos["mint"])
        except Exception as e:
            log.warning(f"[LIVE] balance {pos['name']}: {e}")
            return
        if bal <= 0:
            self._live_missing(key, pos)
            return
        pos.pop("missing_since", None)
        pos["real_qty"] = min(int(pos.get("real_qty") or bal), bal)
        try:
            q = ex.quote(pos["mint"], SOL_MINT, pos["real_qty"])
            value = q["out_amount"] / 1e9
            pos["sol_value"] = value
        except Exception as e:
            log.warning(f"[LIVE] quote {pos['name']}: {e}")
            return
        c = ARMS[pos["arm"]]
        held = (self.now() - pos["t0"]) / 60
        pos["sol_peak"] = max(pos.get("sol_peak") or value, value)
        reason = None
        w = self.watch.get(pos["pool"], {})
        liq = (w.get("p") or {}).get("liq") or 0
        if reason is None and held >= c["max_min"]:
            reason = "time"
        elif reason is None and liq and liq < pos["liq0"] * 0.5:
            reason = "liq-collapse"
        elif reason is None and value <= pos["sol_in"] * (1 - c["sl"]):
            reason = "stop"
        elif (reason is None and pos["sol_peak"] >= pos["sol_in"] * (1 + c["tp"])
              and value <= pos["sol_peak"] * (1 - c["trail"])):
            reason = "trailing"
        elif reason is None and value >= pos["sol_in"] * (1 + c["tp"]):
            # Use executable Jupiter quote value for a real take-profit.
            reason = "target"
        # hard amount stop: close the position regardless of the arm %
        if reason is None and MAX_POS_LOSS_SOL > 0 and value <= pos["sol_in"] - MAX_POS_LOSS_SOL:
            reason = "hard-stop"
        if not reason:
            return
        if self._live_sell(pos, reason) is None:
            return      # no sells; retry only when it is safe (_live_sell)
        self._close_position(key, pos, w.get("p"), reason, held)

    def pulse(self):
        """Call the real exits if the LIVE interval has passed_TICK_SEC. Called from the main loop and from
        safe points of a long tick, so that the stop-loss does not wait for a slow API."""
        HEARTBEAT.beat()        # a long tick that moves forward is not a hang
        t = time.time()
        if t >= self._next_live:
            self._next_live = t + LIVE_TICK_SEC
            with HEARTBEAT.timed("pulse"):
                self.live_tick()
        self.position_pulse()

    def position_pulse(self):
        """Fast paper exits: fresh prices of open positions only, every POSITION_TICK_SEC."""
        if self.quick_source is None or time.monotonic() < self._next_quick:
            return
        self._next_quick = time.monotonic() + POSITION_TICK_SEC
        pools = sorted({v["pool"] for v in self.pos.values() if not v.get("real")},
                       key=lambda a: self._quick_at.get(a, 0))   # at >30 least recently refreshed first
        if not pools:
            return
        try:
            with HEARTBEAT.timed("positions"):
                quotes = {p["pool"]: p for p in self.quick_source.quick(pools)}
                # Jupiter: a fresher price; liquidity (until liq-collapse) stays from DexScreener, without it liq=0 = skip the test
                mint_of = {v["pool"]: v.get("mint") for v in self.pos.values() if not v.get("real")}
                jup = getattr(self.quick_source, "jup_prices", lambda _m: {})(
                    {m for m in mint_of.values() if m})
                for pool in pools:
                    px = jup.get(mint_of.get(pool))
                    if px:
                        quotes[pool] = {**(quotes.get(pool) or {"pool": pool, "liq": 0}), "price": px}
                for p in quotes.values():
                    self._quick_at[p["pool"]] = time.monotonic()
                    self._manage_pool(p["pool"], p)
        except Exception:
            log.exception("[POSITIONS] fast cycle error")

    def live_tick(self):
        """A fast loop only for real positions (LIVE_TICK_SEC)."""
        if LIVE_MODE != "live" or not self.executor:
            return
        self._live_close_attempted = set()
        self._enforce_limits()
        # A halt blocks only new entries. Open real positions must be
        # still watched and closed (stop, trailing, time limit).
        for key in [k for k, v in self.pos.items() if v.get("real")]:
            if key in self._live_close_attempted:
                continue
            pos = self.pos.get(key)
            if pos:
                self._manage_live(key, pos)
                try:
                    if memory is not None:
                        memory.sync_outbox()
                except Exception:
                    pass
                self._save()

    def _current_hard_limit_reasons(self):
        """Returns the reasons for the currently exceeded hard loss limits."""
        reasons = set()
        if self.live_net <= -MAX_LIVE_LOSS_SOL:
            reasons.add("net")
        if MAX_DAILY_LOSS_SOL > 0 and self.day_loss >= MAX_DAILY_LOSS_SOL:
            reasons.add("daily")
        if (MAX_LIVE_DRAWDOWN_SOL > 0
                and self.live_peak - self.live_net >= MAX_LIVE_DRAWDOWN_SOL):
            reasons.add("drawdown")
        return reasons

    def _hard_limit_breached(self):
        """Returns True when any hard loss limit is currently exceeded."""
        return bool(self._current_hard_limit_reasons())

    def _stage_fresh(self):
        """The dashboard (another process) may write the promotion to a file; we read it before our own write."""
        if self._stage is not None and self.persist and os.path.exists(self._stage.path):
            self._stage.reload()
        return self._stage

    def _stage_demote(self, reason):
        st = self._stage_fresh() if getattr(self, "_stage", None) is not None else None
        if st is not None:
            st.demote(reason)
            if self.persist:
                st.save()
            _apply_stage(st.stage)

    def _stage_trade(self, clean):
        st = self._stage_fresh() if getattr(self, "_stage", None) is not None else None
        if st is not None:
            st.record_trade(clean)
            if self.persist:
                st.save()

    def _enforce_limits(self):
        """Hard loss limit: daily, drawdown and net. Sets halted and optionally closes all positions."""
        if self.halted and not self.halt_reasons:
            # An older state or a manual halt with no reason: we do not lift the block.
            self.halt_reasons.add("unknown")
        today = dt.date.today()
        if today != self.day:
            self.day = today
            self.day_loss = 0.0
            # A new day resets only the daily limit. The net/drawdown halt
            # stays latched until a conscious reset.
            self.halt_reasons.discard("daily")
            self.halted = bool(self.halt_reasons)
        self.live_peak = max(self.live_peak, self.live_net)
        reasons = self._current_hard_limit_reasons()
        if "net" in reasons:
            log.error(f"[LIVE] HARD LIMIT: net loss {self.live_net:+.4f} SOL <= -{MAX_LIVE_LOSS_SOL} SOL")
        if "daily" in reasons:
            log.error(f"[LIVE] HARD LIMIT: daily loss {self.day_loss:.4f} SOL >= {MAX_DAILY_LOSS_SOL} SOL")
        if "drawdown" in reasons:
            log.error(f"[LIVE] TWARDY LIMIT: drawdown {self.live_peak - self.live_net:.4f} SOL >= {MAX_LIVE_DRAWDOWN_SOL} SOL")
        new_reasons = reasons - self.halt_reasons
        if new_reasons:
            self._stage_demote("hard limit: " + ",".join(sorted(reasons)))
            self._notify_hard_limit(new_reasons)
        self.halt_reasons |= reasons
        self.halted = bool(self.halt_reasons)
        if reasons and HARD_LIMIT_CLOSE_ALL:
            self._close_all_live("hard-limit")

    def _notify_hard_limit(self, new_reasons):
        """ntfy on a newly hit hard limit (daily, drawdown, net)."""
        day = f"{self.now() // 86400:.0f}"
        for r in sorted(new_reasons):
            # "net" has the same key as the alert from the sell path: deduplication
            # in the ntfy queue it will not send it a second time the same day.
            key = day if r == "net" else f"{day}:{r}"
            _notify("kill_switch", key, "LIVE: hard limit",
                    f"Bot stopped ({r}): net {self.live_net:+.4f} SOL, "
                    f"daily loss {self.day_loss:.4f} SOL, "
                    f"drawdown {self.live_peak - self.live_net:.4f} SOL")

    def _close_all_live(self, reason):
        """A forced exit from all open positions after a hard loss limit is hit."""
        attempted = getattr(self, "_live_close_attempted", None)
        if attempted is None:
            attempted = set()
            self._live_close_attempted = attempted
        for key in [k for k, v in self.pos.items() if v.get("real")]:
            attempted.add(key)
            pos = self.pos.get(key)
            if not pos:
                continue
            try:
                bal = self.executor.token_balance(pos["mint"])
            except Exception:
                bal = None
            if bal is not None and bal <= 0:
                # no tokens: we treat it as _live_missing, not "try again"
                self._live_missing(key, pos)
                continue
            if self._live_sell(pos, reason) is None:
                continue
            held = (self.now() - pos["t0"]) / 60
            self._close_position(key, pos, self.watch.get(pos["pool"], {}).get("p"), reason, held)
        try:
            if memory is not None:
                memory.sync_outbox()
        except Exception:
            pass
        self._save()

    # --- copying signals from watched wallets (Stage 11 - advisory)
    def copy_tick(self):
        """Checks watched wallets for copy signals and records them.

        For every enabled address with copy_watchlist fetches the current snapshot
        wallet, compares with the previous one (taken from the database or memory) and
        detects new holdings (buy), disappearing holdings (sell) and rising activity.
        Everything advisory/paper - never executes real transactions.
        """
        if CopyTrader is None or CopyWatchlist is None:
            return
        # Persistent watcher: cache/circuit-breaker must survive between ticks.
        tracker = getattr(self, "_copy_tracker", None)
        if tracker is None:
            try:
                tracker = self._copy_tracker = WalletTracker()
            except Exception as e:
                log.debug(f"copy_tick: cannot create WalletTracker: {e}")
                return
        # Copy option setting: auto_copy and the minimum confidence
        auto_copy = COPY_AUTO_COPY  # default False (paper/ advisory)
        min_confidence = COPY_CONFIDENCE_MIN
        self._copy_trader.auto_copy = auto_copy
        self._copy_trader.confidence_min = min_confidence
        try:
            addresses = self._copy_trader.watchlist.addresses(enabled_only=True)
        except Exception as e:
            log.debug(f"copy_tick: cannot fetch the watchlist: {e}")
            return
        if not addresses:
            return
        # Bounded polling (Phase D2): do not hammer providers for large watchlists.
        # Process a rotating slice each tick; the rest follows in later cycles.
        bs = max(1, int(COPY_WALLET_BATCH_SIZE))
        start = self._copy_wallet_offset % len(addresses)
        batch = (addresses[start:] + addresses[:start])[:bs]
        began = time.monotonic()
        for done, addr in enumerate(batch):
            if done and time.monotonic() - began >= COPY_CYCLE_BUDGET_SEC:
                log.info(f"copy_tick: budget {COPY_CYCLE_BUDGET_SEC:.0f} s, checked {done}/{len(batch)} wallets")
                break
            self._copy_wallet_offset = (start + done + 1) % len(addresses)
            COPY_HEARTBEAT.beat()
            try:
                current = tracker.fetch(addr)
            except Exception:
                continue
            if current is None:
                continue
            # Phase C1: load persisted baseline instead of in-memory only.
            prev_row = None
            baseline_ts = None
            try:
                from ml.ml_base.wallet import latest_wallet_snapshot
                prow = latest_wallet_snapshot(addr)
                if isinstance(prow, dict):
                    age = None
                    try:
                        age = time.time() - float(prow.get("ts") or 0)
                    except (TypeError, ValueError):
                        age = None
                    # Convert persisted row to a dict usable by detect_copy_signals.
                    holdings = []
                    try:
                        import json as _json
                        raw = prow.get("holdings_json")
                        if isinstance(raw, str):
                            holdings = _json.loads(raw)
                        elif isinstance(raw, list):
                            holdings = raw
                    except Exception:
                        holdings = []
                    prev_row = {
                        "address": addr,
                        "holdings": holdings if isinstance(holdings, list) else [],
                        "tx_count_24h": prow.get("tx_count_24h"),
                        "timestamp": prow.get("ts"),
                        "baseline_ts": prow.get("baseline_ts") or prow.get("ts"),
                        "data_quality": prow.get("data_quality"),
                        "finality_status": prow.get("finality_status"),
                        "snapshot_digest": prow.get("snapshot_digest"),
                        "latest_signature": prow.get("latest_signature"),
                        "latest_slot": prow.get("latest_slot"),
                    }
                    baseline_ts = prev_row.get("baseline_ts")
            except Exception:
                prev_row = self._copy_prev.get(addr)
            # Stale baseline / finality / freshness handling is fail-closed
            # inside detect_copy_signals.  Signals, snapshot, audit and the
            # checkpoint are committed together (no half-written state).
            try:
                signals = self._copy_trader.check_wallet_atomic(
                    current, prev_row, baseline_ts=baseline_ts,
                    max_event_age_sec=COPY_MAX_EVENT_AGE_SEC,
                    max_snapshot_gap_sec=COPY_MAX_SNAPSHOT_GAP_SEC)
            except Exception as e:
                log.debug(f"copy_tick[{addr[:8]}]: atomic batch failed: {e}")
                signals = []
            self._copy_prev[addr] = current
            self._copy_act(addr, signals)

    def copy_webhook_tx(self, tx):
        """Copy signals from a single transaction `raw` of a Helius webhook."""
        if self._copy_trader is None:
            return []
        try:
            watchlist = self._copy_trader.watchlist
            if "wallets" in SCAN_SOURCES:
                if time.monotonic() >= self._watched_until:
                    self._watched_addresses = set(watchlist.discovery_addresses())
                    self._watched_until = time.monotonic() + 3
                watched = self._watched_addresses
            else:
                watched = set(watchlist.addresses(enabled_only=True))
        except Exception as e:
            log.warning(f"copy_webhook: cannot fetch the watchlist: {type(e).__name__}")
            return []
        if "wallets" in SCAN_SOURCES:
            if LIVE_MODE == "quote":
                try:
                    strategy_lab.lab_wallet_feed.receive(tx, watched)
                except Exception as exc:
                    log.warning("PAPER wallet feed: %s", type(exc).__name__)
                return self.discovery.receive(tx, watched)
            return []
        self._copy_trader.auto_copy = COPY_AUTO_COPY
        self._copy_trader.confidence_min = COPY_CONFIDENCE_MIN
        sig, out = helius_webhook.signature(tx), []
        for prev, cur in helius_webhook.snapshots(tx, watched):
            addr = cur["address"]
            # Per wallet: re-delivery after a partial error does not repeat the successful ones.
            if sig and (sig, addr) in self._copy_seen_sigs:
                continue
            try:
                # A partial snapshot must not reach the database that polling reads from.
                signals = self._copy_trader.check_wallet_atomic(
                    cur, prev, baseline_ts=prev["timestamp"],
                    max_event_age_sec=COPY_MAX_EVENT_AGE_SEC,
                    max_snapshot_gap_sec=COPY_MAX_SNAPSHOT_GAP_SEC,
                    persist_snapshot=False)
            except Exception as e:
                log.warning(f"copy_webhook[{addr[:8]}]: atomic batch failed: {type(e).__name__}")
                continue
            if self._copy_act(addr, signals) and sig:
                self._copy_seen_sigs.append((sig, addr))
            out += signals
        return out

    def _copy_act(self, addr, signals):
        """Decisions and paper execution for the signals of a single wallet; False after an error."""
        if signals:
            log.debug(f"copy_tick[{addr[:8]}]: detected {len(signals)} copy signal(s)")
        if (signals and COPY_DECISION_ENABLED and self._copy_decider is not None):
            # Stage 3: every proposal goes through the central Engine risk
            # gate. No signing, order submission or real execution exists.
            self._jupiter_adapter()
            try:
                with self._copy_lock:
                    self._process_copy_batch(addr, signals, self._copy_context())
            except Exception as e:
                log.warning(f"copy_tick[{addr[:8]}]: decision/paper failed: {type(e).__name__}")
                return False
        return True

    @staticmethod
    def _copy_context():
        return {"wallet_status": "ACTIVE", "copy_capital_sol": COPY_MAX_TOTAL_EXPOSURE_SOL,
                "slippage_bps": None, "max_quote_age_sec": COPY_MAX_QUOTE_AGE_SEC}

    def copy_retry_exits(self):
        """Retries copied sells that did not go through (e.g. no quote); otherwise
        the position would stay open forever, because the source wallet has nothing left to sell."""
        if not (COPY_DECISION_ENABLED and COPY_PAPER_EXECUTION_ENABLED and self._copy_decider
                and self._copy_paper and self._copy_paper_positions):
            return
        for sig in self._copy_paper_positions.missed_exits():
            self._jupiter_adapter()
            with self._copy_lock:
                self._process_copy_batch(sig["address"], [sig], {**self._copy_context(), "late_exit": True})
                if any(f.get("status") == "FILLED" for f in self._copy_last_fills):
                    log.info(f"[COPY] retried sell {sig['token']} executed")

    def _copy_buys_stopped(self):
        """Pause and emergency stop from the dashboard. No entry (nobody clicked) = copying works."""
        try:
            return get_copy_module_status(self._copy_decider.db_path)["status"] in ("PAUSED", "EMERGENCY")
        except Exception as e:
            log.warning(f"[COPY] I do not know the module state, pausing buys: {type(e).__name__}")
            return True

    def _process_copy_batch(self, addr, signals, ctx):
        # Apply each simulated fill before sizing or authorizing the next one.
        self._copy_last_decisions, self._copy_last_fills = [], []
        stopped = {**ctx, "wallet_status": "PAUSED"} if self._copy_buys_stopped() else ctx
        for signal in signals:
            sig_ctx = stopped if signal.get("event_type") == EVENT_BUY else ctx     # exits always
            positions = ({} if self._copy_paper_positions is None else
                         {r["mint"]: r for r in
                          self._copy_paper_positions.positions(address=addr, sizing_only=True)})
            decisions = self._copy_decider.decide_signals(
                [signal], context=sig_ctx, positions=positions, quote_client=self._copy_quote_client)
            self._copy_last_decisions.extend(decisions)
            if COPY_PAPER_EXECUTION_ENABLED and self._copy_paper is not None:
                self._copy_last_fills.extend(self._copy_paper.execute_decisions(decisions, context=sig_ctx))

    # --- report
    def report(self):
        """Logs arm performance, the champion, the LIVE state and the bot memory."""
        lines, champion, best = [], None, 0
        for arm in ARMS:
            n, avg, med, win, worst = self._arm_stats(arm)
            if not n:
                lines.append(f"  {arm:15s} no trades")
                continue
            lines.append(f"  {arm:15s} n={n:3d} win={win:.0%} avg={avg:+.1f}% med={med:+.1f}% worst={worst:+.0f}%")
            if n >= MIN_N and avg > best and med > -5:
                champion, best = arm, avg
        live = (f" | LIVE: {self._live_open_count()} open, net {self.live_net:+.4f} SOL"
                if LIVE_MODE != "off" else "")
        head = (f"REPORT | watched: {len(self.watch)} | open: {len(self.pos)} | "
                f"champion: {champion or 'none (too little data / nothing earns)'}{live}")
        log.info(head + "\n" + "\n".join(lines))
        if memory:
            try:
                memory.trim()
                mem = memory.summary()
                if mem:
                    log.info("MEMORY\n" + "\n".join("  " + x for x in mem))
            except Exception as e:
                log.warning(f"memory: {e}")
        if ai_advisor and self.trades:
            ai_advisor.review_async(self.trades)


def _start_rejection_observer():
    """Run passive false-rejection analysis in a background thread.

    The observer only fetches public market data for tokens the bot rejected.
    It never buys, sells or touches the trading path.  A daemon thread keeps
    slow HTTP calls away from the main scan/tick loop.
    """
    if RejectionObserver is None:
        return None
    observer = RejectionObserver()

    def loop():
        last_stats_log = time.monotonic()
        while True:
            try:
                if time.monotonic() - last_stats_log >= 300:
                    last_stats_log = time.monotonic()
                    log.info("observer data: cache=%s pauses_429=%s",
                             observer._cache.stats, observer._backoff.stats)
                stats = observer.run_due(limit=5)
                if stats.get("due"):
                    log.info(
                        "rejection observation: due=%s watched=%s "
                        "no_data=%s unknown=%s expired=%s",
                        stats["due"], stats["observed"],
                        stats["data_unavailable"], stats["unknown"],
                        stats.get("expired", 0),
                    )
            except Exception as e:
                log.debug(f"rejection observer: {e}")
            time.sleep(min(OBSERVER_TICK_SEC, 30) if LIVE_MODE == "quote" else OBSERVER_TICK_SEC)

    threading.Thread(target=loop, daemon=True, name="rejection-observer").start()
    return observer


def _start_copy_thread(eng, interval=COPY_TICK_SEC):
    """copy_tick in its own thread: polling wallets takes tens of seconds.

    Writes only to its own tables (a new connection per query); the Engine state is only read."""
    def loop():
        COPY_HEARTBEAT.thread_id = threading.get_ident()
        while True:
            start = time.monotonic()
            try:
                with COPY_HEARTBEAT.timed("copy"):
                    eng.copy_tick()
            except Exception:
                log.exception("Error in copy_tick")
            time.sleep(max(1.0, interval - (time.monotonic() - start)))
    thread = threading.Thread(target=loop, daemon=True, name="copy-tick")
    thread.start()
    return thread


def _start_copy_retry(eng, interval=60):
    """A separate thread, because in webhook mode with no new transactions nothing else runs."""
    def loop():
        while True:
            time.sleep(interval)
            try:
                eng.copy_retry_exits()
            except Exception:
                log.exception("Error when retrying copied sells")
    threading.Thread(target=loop, daemon=True, name="copy-retry").start()


def _watch_webhook(webhook_id: str, key: str):
    """Helius disables the webhook after a series of delivery errors: check it hourly."""
    while True:
        try:
            helius_webhook.ensure_active(webhook_id, key)
        except Exception as e:  # type only: the text may contain a URL with a key
            log.error(f"webhook: check error: {type(e).__name__}")
        time.sleep(3600)


def _start_copy_source(eng) -> str:
    """A Helius webhook, when there is a secret and a working port; otherwise polling. Never both at once."""
    discovery = "wallets" in SCAN_SOURCES
    if discovery and (LIVE_MODE != "quote" or eng._copy_trader is None):
        eng.discovery.status = "unavailable"
        return "unavailable"
    secret = os.getenv("HELIUS_WEBHOOK_SECRET", "").strip()
    if secret:
        def handle(tx):
            COPY_HEARTBEAT.thread_id = threading.get_ident()
            with COPY_HEARTBEAT.timed("copy"):
                return eng.copy_webhook_tx(tx)
        try:
            port = int(os.getenv("HELIUS_WEBHOOK_PORT", ""))
            if not 0 < port < 65536:
                raise ValueError("port outside the range 1-65535")
            server = helius_webhook.serve(port, secret, handle)
        except (ValueError, OSError) as e:
            log.error(f"webhook: not started (HELIUS_WEBHOOK_PORT): {e}; polling stays")
        else:
            threading.Thread(target=helius_webhook.report, args=(server,),
                             daemon=True, name="webhook-stats").start()
            webhook_id = os.getenv("HELIUS_WEBHOOK_ID", "").strip()
            if webhook_id:
                key = helius_webhook.api_key(RPC)
                if key:
                    threading.Thread(target=_watch_webhook, args=(webhook_id, key),
                                     daemon=True, name="webhook-watch").start()
                else:
                    log.warning("webhook: no Helius key in SOLANA_RPC; without re-enabling")
            if discovery:
                eng.discovery.status = "webhook"
            return "webhook"
    if discovery:
        eng.discovery.status = "missing_webhook"
        log.error("The wallet scanner requires a Helius webhook. Polling disabled.")
        return "missing_webhook"
    _start_copy_thread(eng)
    return "polling"


def _log_live_readiness(executor):
    """Readiness for NEW entries. Does not abort startup: existing positions must be
    also handled at a low balance (entries are blocked by ``Engine._sol_ok``)."""
    try:
        bal = executor.sol_balance() / 1e9
    except Exception as e:
        log.error(f"[LIVE] I cannot read the balance ({e}); new entries paused until a successful "
                  "read, existing positions are handled")
        return
    log.warning(f"LIVE MODE | wallet {executor.pub} | balance {bal:.4f} SOL | "
                f"{TRADE_SOL} SOL/position | loss limit {MAX_LIVE_LOSS_SOL} SOL")
    if bal < TRADE_SOL + LIVE_MIN_SOL:
        log.error(f"[LIVE] not enough SOL for new entries: {bal:.4f}, needs min. "
                  f"{TRADE_SOL + LIVE_MIN_SOL:.4f}; existing positions are handled")
    if bal < LIVE_MIN_EXIT_SOL:
        log.error(f"[LIVE] not enough SOL for sell fees (< {LIVE_MIN_EXIT_SOL}); "
                  "top up the wallet - sells are paused")


COPY_HISTORY_DAYS = 30      # the dashboard computes decision statistics from these tables, so longer than the snapshots


def _prune_wallet_history():
    try:
        from ml.ml_base.wallet import prune_wallet_snapshots
        # Copy signals keep their own amounts, so their snapshots are not protected.
        # Small batches with a pause: the write lock lasts about a second, so the bot writes do not get
        # "database is locked" (the wait limit is 5 s).
        report = prune_wallet_snapshots(max(WALLET_RETENTION_DAYS * 86400, 3600),
                                        apply=True, keep_signal_rows=False,
                                        batch_size=10, pause_sec=0.5)
        log.info(f"[RETENTION] wallets: removed {report['deleted_rows']} snapshots, "
                 f"{report['deleted_changes']} changes")
        from ml.ml_base.copy_trading import prune_copy_history
        log.info(f"[RETENTION] copying: removed "
                 f"{prune_copy_history(COPY_HISTORY_DAYS * 86400, pause_sec=0.5)}")
    except Exception as e:          # housekeeping must not stop the bot
        log.warning(f"[RETENTION] wallets: skipped: {e}")


def daily_retention(eng):
    """Once a day: old trades (ledger and LIVE CSV) and wallet history.

    Wallet history runs in a separate thread (takes about a minute), so as not to hold up
    of the bot loop. Returns that thread or None.
    """
    if TRADE_RETENTION_DAYS > 0:
        try:
            if eng.ledger is not None:
                eng.prune_paper_history(TRADE_RETENTION_DAYS)
            trade_retention.prune_configured(
                [LIVE_TRADES_FILE], TRADE_RETENTION_DAYS,
                log=lambda r: log.warning(f"[RETENTION] {r['path']}: removed {r['removed']}, "
                                          f"remained {r['kept']} (copy: {r['backup']}) {r['error'] or ''}"))
        except Exception as e:      # next attempt in a day; does not block wallet cleanup
            log.warning(f"[RETENTION] trades: skipped: {e}")
    if PHONE or WALLET_RETENTION_DAYS <= 0:
        return None
    worker = threading.Thread(target=_prune_wallet_history, name="wallet-retention", daemon=True)
    worker.start()
    return worker


def _loop_step(name, fn):
    """A main-loop step in its own try: an error in one step does not skip the next ones, and the alarm
    (ntfy) fires at most once an hour per step."""
    try:
        with HEARTBEAT.timed(name):
            fn()
    except Exception:
        log.exception(f"Error in the loop: step {name}")
        _notify("loop_error", f"{name}:{int(time.time() // 3600)}",
                "CryptoBot: error in the loop", f"step {name} raised an exception, details in the log")


def main():
    """Starts the bot: validates LIVE mode, creates the Engine and runs the main loop."""
    executor = None
    from jupiter_exec import Jupiter, load_keypair
    executor = Jupiter(load_keypair() if LIVE_MODE == "live" else None)
    if LIVE_MODE == "live":
        if os.getenv("LIVE_CONFIRM", "").upper() != "YES":
            raise SystemExit("LIVE_MODE=live requires LIVE_CONFIRM=YES (conscious consent to real funds)")
        _log_live_readiness(executor)
    if LIVE_MODE == "live" and not live_gate.live_entries_allowed():
        log.error(f"[LIVE] {live_gate.BLOCK_REASON}. Existing positions are still handled, "
                  "but automatic selling has a known bug (B0) - supervise them manually.")
    eng, src = Engine(executor=executor), LiveSource()
    eng.adopt_unledgered_paper()
    eng.reconcile()
    if LIVE_MODE == "quote" and SHADOW_ENABLED and JupiterQuoteAdapter is not None:
        try:
            import shadow_wallet
            if PHONE:
                shadow_wallet.initialize(shadow_wallet.database(STATE_FILE), ARMS, mode="paper")
            eng.shadow_wallet = shadow_wallet.start(
                shadow_wallet.database(STATE_FILE), ARMS, eng._jupiter_adapter(), _notify)
        except Exception:
            log.exception("SHADOW wallet not started")
    if LIVE_MODE != "live":
        eng._save()
    if not PHONE:
        _start_server_workers()
    _run_engine(eng, src)


def _start_server_workers():
    _start_rejection_observer()
    if LIVE_MODE == "quote":
        threading.Thread(target=strategy_lab.run, args=(log,), name="strategy-lab", daemon=True).start()
        from paper_filters import run as compare_filters
        threading.Thread(target=compare_filters, args=(log,), daemon=True, name="paper-filters").start()
    token_intel.start_stream(log)
    try:
        from settings_admin import notify
        notify.start_worker()
        from settings_admin import maintenance
        maintenance.start_scheduler()
        if not os.getenv("BOT_SUPERVISED_START"):   # a restart from the dashboard is already reported by the bot_restarted
            notify.emit("bot_started", f"{time.time():.0f}", "CryptoBot: the bot has started",
                    f"Bot started, mode {LIVE_MODE}.")
    except Exception as e:
        log.warning(f"ntfy: not started: {e}")


def _run_engine(eng, src):
    label = {"quote": "QUOTE (paper + Jupiter quotes)", "live": "LIVE"}[LIVE_MODE]
    log.info(f"Start dex_bot ({label}). "
             + ("No real funds are used." if LIVE_MODE != "live" else "WARNING: real funds."))

    ADAPTIVE_SEC = float(os.getenv("ADAPTIVE_SEC", "300"))
    next_wallet = next_scan = next_tick = next_report = next_adaptive = next_ml = 0.0
    next_retention = next_switches = 0.0
    if LIVE_MODE != "live" and POSITION_TICK_SEC > 0:     # in LIVE we do not delay real exits
        eng.quick_source = src
    _start_watchdog()
    if not PHONE:
        log.info(f"Wallet event source: {_start_copy_source(eng)}")
        _start_copy_retry(eng)
    if "wallets" in SCAN_SOURCES and LIVE_MODE == "quote":
        eng._save()
    while True:
        # hang diagnosis: when a loop turn takes > 15 min, thread stacks go to the log ("Timeout ("), co 15 min
        faulthandler.dump_traceback_later(900, repeat=True)
        try:
            t = time.time()
            if t >= next_switches:
                next_switches = t + 5.0
                refresh_strategy_switches()
            # A deadline set before the call: after an error the step does not fire every second.
            if t >= next_retention:
                next_retention = t + 86400.0
                _loop_step("retention", lambda: daily_retention(eng))
            if "wallets" in SCAN_SOURCES and t >= next_wallet:
                next_wallet = t + 5.0
                _loop_step("wallets", lambda: eng.scan_wallets(src))
            if SCAN_SOURCES != ["wallets"] and t >= next_scan:
                next_scan = t + SCAN_SEC
                _loop_step("scan", lambda: eng.scan(src))
            if t >= next_tick:                  # entries + paper exits
                next_tick = t + TICK_SEC
                _loop_step("tick", lambda: eng.tick(src))
            try:
                eng.pulse()                     # real exits on Jupiter quotes
            except Exception:
                log.exception("Error in the loop: step pulse")
            if t >= next_report:
                next_report = t + REPORT_SEC
                _loop_step("report", eng.report)
            if PAPER_ADAPTIVE_MODE and t >= next_adaptive:
                HEARTBEAT.beat()
                try:
                    from ml.ml_base.adaptive_strategy import compute_adaptive_ranking
                    from ml.ml_base.market_regime import classify_regime
                    md = _fetch_sol_market_data()
                    regime = classify_regime(md) if md else None
                    mode = "PAPER_ADVISORY" if PAPER_ADAPTIVE_MODE else "OBSERVE_ONLY"
                    rec = compute_adaptive_ranking(regime=regime, mode=mode)
                    log.info(f"[adaptive] status={rec.get('status')} regime={rec.get('regime')} ranking={rec.get('recommended_ranking') or rec.get('ranking')}")
                except Exception as e:
                    log.debug(f"adaptive ranking update failed: {e}")
                next_adaptive = t + ADAPTIVE_SEC
            if ML_LEARNER_SHADOW and t >= next_ml:   # learning in a separate thread, does not block the loop
                next_ml = t + ML_LEARNER_RETRAIN_SEC
                def _ml_retrain():
                    try:
                        from ml.ml_base.strategy_learner import retrain
                        retrain()
                    except Exception as e:
                        log.warning(f"[ML] retrain failed: {e}")
                threading.Thread(target=_ml_retrain, name="ml-retrain", daemon=True).start()
        except Exception:
            log.exception("Error in the loop")
        time.sleep(min(1.0, TICK_SEC))

if __name__ == "__main__":
    main()
