"""
A lightweight web dashboard for the bot - standard library only, zero new dependencies.

Uruchom:  python gui/app.py   ->  http://127.0.0.1:8765

The dashboard computes nothing on its own: it reads the files the bot already writes
(dex_state.json, dex_trades.csv, dex_live_trades.csv, dex_memory.json)
and shows positions, results, memory and logs. It can also start and
stop the bot as a child process (the Start/Stop button).

Deliberately there is NO database, framework or trading API here: the bot remains
the only place that opens positions. The dashboard is just a window.
"""


# Table of contents (sections):
# 1. Configuration and file paths
# 2. Loading data (state, trades, memory, logs)
# 3. Bot process handling (Start/Stop)
# 4. HTTP server and endpoints
# 5. Rendering views (HTML)
import base64
import os
import sys
import csv
import gzip
import hmac
import html
import ipaddress
import json
import secrets
import math
import time
import re
import shlex
import signal
import subprocess
import threading
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import envfile
from gui import micro_ai
import gmgn
envfile.load()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo directory, not gui/
if ROOT not in sys.path:                 # so that `import dex_bot` worked at `python gui/app.py`
    sys.path.insert(0, ROOT)
import fx
import live_stage
import live_gate
import settings_admin
import paper_wallet
import price_trail
import shadow
import shadow_wallet
ENV_FILE = envfile.env_path()

try:
    import paper_trades
except Exception:  # pragma: no cover - the module is in the repo; missing = empty PAPER history
    paper_trades = None

try:
    from rpc_manager import RpcManager as _RpcManager
except Exception:  # pragma: no cover - optional
    _RpcManager = None

try:
    RPC_MANAGER = _RpcManager.from_env() if _RpcManager is not None else None
except Exception:  # pragma: no cover - optional
    RPC_MANAGER = None

def _load_setup_module():
    """A shared .env write with the CLI wizard - without copying the logic."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("cryptobot_setup", os.path.join(ROOT, "tools", "setup.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

SETUP = _load_setup_module()
HOST = os.getenv("GUI_HOST", "127.0.0.1")
PORT = int(os.getenv("GUI_PORT", "8765"))
GUI_AUTH_TOKEN = os.getenv("GUI_AUTH_TOKEN", "").strip()
# Generated on every dashboard start, never printed anywhere.
SESSION_TOKEN = secrets.token_urlsafe(32)
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
REFRESH_MS = int(os.getenv("GUI_REFRESH_MS", "3000"))

# --- OHLCV (Phase B1, read-only) -------------------------------------------
_OHLCV_CACHE = {}          # pool -> {"ts": float, "candles": list}
_OHLCV_POOL_BY_MINT = {}    # mint -> {"ts": float, "pool": str}
_OHLCV_CALL_TIMES = []      # epoch seconds of upstream calls
_OHLCV_BACKOFF_UNTIL = 0.0
_OHLCV_LOCK = threading.Lock()
OHLCV_CACHE_TTL = 45
OHLCV_POOL_CACHE_TTL = 300
OHLCV_RATE_LIMIT = 8
OHLCV_RATE_WINDOW = 60
OHLCV_BACKOFF_SECONDS = 60
# The dashboard runs for weeks: without a limit every open chart (pool x interval x before)
# would stay in memory forever. The oldest entries drop out first.
OHLCV_CACHE_MAX = 256
OHLCV_POOL_CACHE_MAX = 512


def _valid_base58(value):
    return bool(value) and bool(re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", str(value).strip()))


def _ohlcv_rate_ok():
    global _OHLCV_BACKOFF_UNTIL
    now = time.time()
    with _OHLCV_LOCK:
        if now < _OHLCV_BACKOFF_UNTIL:
            return False, "rate limited (backoff)"
        _OHLCV_CALL_TIMES[:] = [t for t in _OHLCV_CALL_TIMES if now - t < OHLCV_RATE_WINDOW]
        if len(_OHLCV_CALL_TIMES) >= OHLCV_RATE_LIMIT:
            return False, "rate limited"
        _OHLCV_CALL_TIMES.append(now)
        return True, None


def _cache_put_bounded(cache, key, value, max_entries):
    """Write to the cache with a size limit; call under _OHLCV_LOCK. Removes entries with the oldest "ts"."""
    cache[key] = value
    excess = len(cache) - max_entries
    if excess > 0:
        for old in sorted(cache, key=lambda k: cache[k].get("ts", 0))[:excess]:
            del cache[old]


def _ohlcv_set_backoff(seconds=OHLCV_BACKOFF_SECONDS):
    global _OHLCV_BACKOFF_UNTIL
    with _OHLCV_LOCK:
        _OHLCV_BACKOFF_UNTIL = max(_OHLCV_BACKOFF_UNTIL, time.time() + seconds)


def _geckoterminal_get(path):
    url = "https://api.geckoterminal.com/api/v2" + path
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "cryptobot-gui"})
    try:
        with urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.getcode(), json.loads(raw), None
            except (ValueError, json.JSONDecodeError):
                return resp.getcode(), None, "invalid JSON"
    except HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        if e.code == 429:
            _ohlcv_set_backoff()
        return e.code, None, f"HTTP {e.code}"
    except (URLError, TimeoutError, OSError) as e:
        return None, None, str(e) or "network error"


def _extract_pool_address(data):
    candidates = []
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            candidates.extend(data["data"])
        elif isinstance(data.get("data"), dict):
            candidates.append(data["data"])
        if isinstance(data.get("pools"), list):
            candidates.extend(data["pools"])
        if "address" in data or "pool_address" in data:
            candidates.append(data)
    elif isinstance(data, list):
        candidates.extend(data)
    for item in candidates:
        if not isinstance(item, dict):
            continue
        attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
        attrs = attrs or {}
        for key in ("address", "pool_address"):
            value = attrs.get(key)
            if value is None:
                value = item.get(key)
            if _valid_base58(value):
                return str(value).strip()
        ident = item.get("id")
        if isinstance(ident, str) and "_" in ident:
            part = ident.split("_", 1)[-1]
            if _valid_base58(part):
                return part
        rel = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
        for rel_name in ("pool", "base_token"):
            rel_data = (rel.get(rel_name) or {}).get("data") if isinstance(rel, dict) else None
            if isinstance(rel_data, dict):
                rid = rel_data.get("id")
                if isinstance(rid, str) and "_" in rid:
                    part = rid.split("_", 1)[-1]
                    if _valid_base58(part) and rel_name == "pool":
                        return part
    return None


def _resolve_pool_from_mint(mint):
    mint = mint.strip()
    if not _valid_base58(mint):
        return None, "invalid mint"
    now = time.time()
    with _OHLCV_LOCK:
        cached = _OHLCV_POOL_BY_MINT.get(mint)
        if cached and now - cached["ts"] < OHLCV_POOL_CACHE_TTL:
            return cached["pool"], None
    ok, err = _ohlcv_rate_ok()
    if not ok:
        return None, err
    status, data, err = _geckoterminal_get(f"/networks/solana/tokens/{mint}/pools?page=1")
    if err or status != 200 or not isinstance(data, dict):
        # Try a direct token lookup as a fallback for environments where the
        # pools listing is unavailable.
        status2, data2, err2 = _geckoterminal_get(f"/networks/solana/tokens/{mint}")
        if (not err2 and status2 == 200 and isinstance(data2, dict)):
            data, status, err = data2, status2, err2
        else:
            return None, err or err2 or "pool resolution failed"
    pool = _extract_pool_address(data)
    if not pool:
        return None, "pool not found"
    with _OHLCV_LOCK:
        _cache_put_bounded(_OHLCV_POOL_BY_MINT, mint, {"ts": time.time(), "pool": pool},
                           OHLCV_POOL_CACHE_MAX)
    return pool, None


def fetch_ohlcv(mint="", pool="", before=None, before_timestamp=None, limit=100, timeframe="minute", aggregate=1):
    """Read-only GMGN token candles with GeckoTerminal pool fallback.

    Supports minute/hour/day timeframes and a ``before`` timestamp (unix
    seconds) for historical ranges.  Returns
    ``{"candles": [...], "stale": bool, "error": str|None}``.  On failure it
    never synthesises zero candles; a stale cached series is returned when
    available.
    """
    mint = (mint or "").strip()
    pool = (pool or "").strip()
    timeframe = (timeframe or "minute").strip().lower()
    if timeframe not in ("minute", "hour", "day"):
        timeframe = "minute"
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 1000))
    try:
        aggregate = int(aggregate)
    except (TypeError, ValueError):
        aggregate = 1
    if aggregate < 1:
        aggregate = 1

    if not mint and not pool:
        return {"candles": [], "stale": False, "error": "missing mint or pool"}
    if mint and not _valid_base58(mint):
        return {"candles": [], "stale": False, "error": "invalid mint"}
    if pool and not _valid_base58(pool):
        return {"candles": [], "stale": False, "error": "invalid pool"}

    if before is None:
        before = before_timestamp
    if mint and timeframe == "minute" and aggregate == 1 and gmgn.available():
        key = ("gmgn", mint, limit, before)
        now = time.time()
        with _OHLCV_LOCK:
            saved = _OHLCV_CACHE.get(key)
            if saved and now - saved["ts"] < OHLCV_CACHE_TTL:
                return {"candles": saved["candles"], "source": "gmgn", "stale": False, "error": None}
        try:
            stop = int(before) if before is not None else int(now) + 1
            candles = gmgn.candles(mint, stop - limit * 60, stop, key=config_get("GMGN_API_KEY", ""))
        except (gmgn.Unavailable, ValueError, TypeError):
            candles = []
        if candles:
            with _OHLCV_LOCK:
                _cache_put_bounded(_OHLCV_CACHE, key, {"ts": now, "candles": candles}, OHLCV_CACHE_MAX)
            return {"candles": candles, "source": "gmgn", "stale": False, "error": None}

    if not pool:
        pool, err = _resolve_pool_from_mint(mint)
        if not pool:
            return {"candles": [], "stale": False, "error": err or "pool not found"}

    cache_key = (pool, timeframe, aggregate, limit, before)
    now = time.time()
    with _OHLCV_LOCK:
        cached = _OHLCV_CACHE.get(cache_key)
        if not isinstance(cached, dict) and before is None and (timeframe, aggregate, limit) == ("minute", 1, 100):
            cached = _OHLCV_CACHE.get(pool)
        if isinstance(cached, dict) and now - cached.get("ts", 0) < OHLCV_CACHE_TTL:
            return {"candles": list(cached.get("candles", [])), "stale": False, "error": None}

    ok, err = _ohlcv_rate_ok()
    if not ok:
        if isinstance(cached, dict):
            return {"candles": list(cached.get("candles", [])), "stale": True, "error": None}
        return {"candles": [], "stale": False, "error": err}

    path = f"/networks/solana/pools/{pool}/ohlcv/{timeframe}?aggregate={aggregate}&limit={limit}"
    if before is not None:
        try:
            path += f"&before_timestamp={int(before)}"
        except (TypeError, ValueError):
            pass
    status, data, err = _geckoterminal_get(path)
    if err or status != 200 or not isinstance(data, dict):
        if isinstance(cached, dict):
            return {"candles": list(cached.get("candles", [])), "stale": True, "error": None}
        return {"candles": [], "stale": False, "error": err or f"HTTP {status}"}

    raw_list = (((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list"))
    if not isinstance(raw_list, list):
        if isinstance(cached, dict):
            return {"candles": list(cached.get("candles", [])), "stale": True, "error": None}
        return {"candles": [], "stale": False, "error": "no candles"}

    parsed = []
    seen_ts = set()
    for row in raw_list:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        try:
            ts = int(row[0])
            op = float(row[1]); hi = float(row[2]); lo = float(row[3]); cl = float(row[4])
            vol = float(row[5]) if len(row) > 5 and row[5] is not None else 0.0
        except (TypeError, ValueError):
            continue
        if not all(isinstance(x, float) and math.isfinite(x) for x in (op, hi, lo, cl, vol)):
            continue
        if ts in seen_ts:
            continue
        seen_ts.add(ts)
        parsed.append([ts, op, hi, lo, cl, vol])
    if not parsed:
        if isinstance(cached, dict):
            return {"candles": list(cached.get("candles", [])), "stale": True, "error": None}
        return {"candles": [], "stale": False, "error": "no candles"}

    parsed.sort(key=lambda c: c[0])
    with _OHLCV_LOCK:
        _cache_put_bounded(_OHLCV_CACHE, cache_key, {"ts": time.time(), "candles": parsed},
                           OHLCV_CACHE_MAX)
        if before is None and (timeframe, aggregate, limit) == ("minute", 1, 100):
            _cache_put_bounded(_OHLCV_CACHE, pool, {"ts": time.time(), "candles": parsed},
                               OHLCV_CACHE_MAX)
    return {"candles": parsed, "stale": False, "error": None}


ohlcv = fetch_ohlcv

# Backwards-friendly aliases used by tests / future UI code.

STATE_FILE = os.getenv("DEX_STATE_FILE", "dex_state.json")
# PAPER history is in the ledger (database), not in CSV; LIVE still in CSV.
LIVE_TRADES_FILE = os.getenv("DEX_LIVE_TRADES_FILE", "dex_live_trades.csv")
MEMORY_FILE = os.getenv("DEX_MEMORY_STATE", "dex_memory.json")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS", "").strip()

# Optional on-chain data (Stage 9/10) - read-only, never
# do not execute transactions. The import is guarded: the dashboard also works without the ml package.
try:  # pragma: no cover - depends on ml/
    from ml.ml_base.onchain import onchain_summary, latest_onchain_snapshot
    from ml.ml_base.wallet import (wallet_summary, latest_wallet_snapshot,
                                   latest_wallet_baseline, wallet_baseline_age,
                                   is_baseline_fresh)
    _HAVE_ONCHAIN = True
except Exception:  # pragma: no cover - ml unavailable
    onchain_summary = latest_onchain_snapshot = None
    wallet_summary = latest_wallet_snapshot = None
    latest_wallet_baseline = wallet_baseline_age = is_baseline_fresh = None
    _HAVE_ONCHAIN = False

try:  # pragma: no cover - depends on ml/
    from ml.ml_base.market_regime import latest_regime_snapshot, regime_summary
    from ml.ml_base.adaptive_strategy import get_latest_recommendation, is_kill_switch_active
    from ml.ml_base.store import list_strategy_manifests, rejections_summary, regime_coverage
    from ml.ml_base.model_registry import get_champion, list_models
    from ml.ml_base.parameter_optimizer import get_active_config
    _HAVE_STRATEGY_INTEL = True
except Exception:  # pragma: no cover - ml unavailable
    latest_regime_snapshot = regime_summary = None
    get_latest_recommendation = is_kill_switch_active = None
    list_strategy_manifests = rejections_summary = regime_coverage = None
    get_champion = list_models = get_active_config = None
    _HAVE_STRATEGY_INTEL = False

try:
    from ml.ml_base.copy_trading import (
        CopyWatchlist, LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE,
    )
    _HAVE_WATCHLIST = True
except Exception:  # pragma: no cover - the dashboard still works without ML
    CopyWatchlist = None
    LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE = "kol", "smart_money", "whale"
    _HAVE_WATCHLIST = False

try:
    import memory
    _HAVE_MEMORY = True
except Exception:  # pragma: no cover - the dashboard still works without memory
    memory = None
    _HAVE_MEMORY = False

try:
    from ml.ml_base import scan_events as _scan_events_mod
    from ml.ml_base.scan_events import scanner_summary as _scanner_summary
    _HAVE_SCAN_EVENTS = True
except Exception:  # pragma: no cover - the dashboard also works without ML
    _scan_events_mod = None
    _scanner_summary = None
    _HAVE_SCAN_EVENTS = False

scan_events = _scan_events_mod
scanner_summary = _scanner_summary
query_scan_events = getattr(scan_events, "query_scan_events", None) if scan_events is not None else None


def _settings_readable():
    try:
        return settings_admin.settings_path().is_file()
    except Exception:
        return False


def admin_settings_view():
    """Settings for the dashboard: schema, the saved override and the value the bot will use.

    ``source``: "panel" (override from the dashboard), "env" (.env/compose) or "default" (the bot default).
    Keys from SCHEMA are not secrets, so the values can be shown directly.
    """
    out = settings_admin.get_all() if _settings_readable() else {
        k: settings_admin.spec_info(k) for k in settings_admin.SCHEMA}
    env = SETUP.read_env(ENV_FILE)
    for key, info in out.items():
        stored, from_env = info.get("value"), env.get(key) or os.getenv(key)
        info["env_value"] = from_env or ""      # what will come back after „Restore” (removing the override)
        if stored not in (None, ""):
            info.update(effective=stored, source="panel")
        elif from_env not in (None, ""):
            info.update(effective=from_env, source="env")
        else:
            info.update(effective=info.get("default", ""), source="default")
    return out


def admin_settings_clear(keys, actor="owner"):
    """Removes dashboard overrides (.env/defaults apply again). Returns the keys that need a restart."""
    if not isinstance(keys, list) or not keys:
        raise settings_admin.SettingsError("no settings to restore")
    unknown = [k for k in keys if k not in settings_admin.SCHEMA]
    if unknown:
        raise settings_admin.SettingsError(f"{', '.join(map(str, unknown))}: unknown setting")
    for key in keys:
        settings_admin.clear(key, actor)
    return [k for k in keys if settings_admin.SCHEMA[k]["restart"]]


def config_get(key, default=""):
    """Reads .env live - a change from the dashboard works without restarting the dashboard."""
    if key in settings_admin.SCHEMA:
        stored = settings_admin.export().get(key) if _settings_readable() else None
        if stored not in (None, ""):
            return stored
    values = SETUP.read_env(ENV_FILE)
    value = values.get(key)
    if value not in (None, ""):
        return value
    return os.getenv(key, default)

# --- reading bot files -------------------------------------------------

def path(name):
    return name if os.path.isabs(name) else os.path.join(ROOT, name)


def num(x, default=0.0):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else default
    except (TypeError, ValueError):
        return default


def read_json(name, default):
    """The bot writes state with a plain open(...,'w'), so we also hit a half-written file
    write. Three quick attempts are enough - at worst one empty tick."""
    p = path(name)
    for _ in range(3):
        try:
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            time.sleep(0.05)
    return default


_csv_cache = {}


def read_csv(name):
    """The whole file, cached by (mtime, size) - the CSV grows and the dashboard refreshes every 3 s."""
    p = path(name)
    try:
        st = os.stat(p)
    except OSError:
        return []
    key = (name, st.st_mtime_ns, st.st_size)
    rows = _csv_cache.get(key)
    if rows is not None:
        return rows
    try:
        with open(p, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    except (OSError, csv.Error, UnicodeDecodeError):
        return []
    _csv_cache.clear()
    _csv_cache[key] = rows
    return rows


def read_paper_rows(_name=None):
    """PAPER history from the ledger (read-only). Returns (rows, errors).

    The rows have the same shape as the old CSV, plus ``trade_id``. No ledger
    that is an empty history, and the dashboard keeps working.
    """
    try:
        from ml.ml_base.trade_repository import SqliteTradeRepository, default_ledger_path
        path_ = default_ledger_path()
        if not path_.is_file():
            return [], []
        with SqliteTradeRepository(path_, read_only=True) as repo:
            rows = repo.history_rows("PAPER")
    except Exception as exc:
        return [], [f"ledger unavailable: {exc}"]
    return [dict(r, _ordinal=i + 1) for i, r in enumerate(rows)], []


def read_live_rows():
    """LIVE history from the ledger (read-only), in the shape of the old dex_live_trades.csv."""
    try:
        from ml.ml_base.trade_repository import (
            Filters, SqliteTradeRepository, default_ledger_path)
        path_ = default_ledger_path()
        if not path_.is_file():
            return []
        with SqliteTradeRepository(path_, read_only=True) as repo:
            items = repo.page(Filters(mode="LIVE"), sort="exit_ts",
                              descending=False, limit=None).items
    except Exception:
        return []
    return [dict(trade_id=t.trade_id, ts=t.exit_ts, arm=t.arm, name=t.name, mint=t.mint,
                 pool=t.pool, entry_ts=t.entry_ts, entry_price=t.entry_price,
                 exit_price=t.exit_price, qty=t.qty, usd=t.size_usd,
                 pnl_usd=t.pnl_usd, pnl_pct=t.pnl_pct, reason=t.reason,
                 hold_min=t.hold_min, sol_in=t.size_sol, pnl_sol=t.pnl_sol,
                 sol_out=None if t.size_sol is None or t.pnl_sol is None
                 else t.size_sol + t.pnl_sol)
            for t in items]


def ts_label(ts):
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def paper_row(r, trade_id=None):
    return dict(trade_id=trade_id if trade_id is not None else (r.get("trade_id") or None),
                ts=num(r.get("ts")), time=ts_label(r.get("ts")),
                arm=r.get("arm", ""), name=r.get("name", ""),
                mint=r.get("mint", ""), pool=r.get("pool", ""),
                entry_ts=num(r.get("entry_ts")), exit_ts=num(r.get("ts")),
                entry_price=num(r.get("entry_price")), exit_price=num(r.get("exit_price")),
                qty=num(r.get("qty")), usd=num(r.get("usd")),
                pnl_pct=num(r.get("pnl_pct")), pnl_usd=num(r.get("pnl_usd")),
                reason=r.get("reason", ""), hold_min=num(r.get("hold_min")))


def live_row(r):
    return dict(ts=num(r.get("ts")), time=ts_label(r.get("ts")),
                arm=r.get("arm", ""), name=r.get("name", ""), mint=r.get("mint", ""),
                sol_in=num(r.get("sol_in")), sol_out=num(r.get("sol_out")),
                pnl_sol=num(r.get("pnl_sol")), reason=r.get("reason", ""))


def champion_from(rows):
    """Reuse the engine instead of copying the champion thresholds (MIN_N/WINDOW/median)."""
    if not rows:
        return None
    try:
        import dex_bot
    except (Exception, SystemExit):
        return None                    # e.g. a wrong LIVE_MODE in .env - the dashboard should keep working
    try:
        eng = dex_bot.Engine(persist=False)
        eng.trades = rows
        return eng.champion()
    except Exception:
        return None


_ARM_PARAMS = None


def _arm_params(arm):
    """Arm parameters (tp/sl/trail) from dex_bot.ARMS; lazy import, once, as in champion_from."""
    global _ARM_PARAMS
    if _ARM_PARAMS is None:
        try:
            import dex_bot
            _ARM_PARAMS = {k: dict(v) for k, v in (getattr(dex_bot, "ARMS", {}) or {}).items()}
        except (Exception, SystemExit):
            _ARM_PARAMS = {}         # e.g. a wrong LIVE_MODE in .env: a chart without TP/SL lines
    return _ARM_PARAMS.get(arm) or {}


def exit_levels(arm, entry, peak=None, *, take_profit=None):
    """Exit prices of a paper position, computed as in dex_bot.Engine._manage.

    TP and SL are relative to the entry price (with slippage); the trailing stop works only,
    when the peak exceeded TP, and is ``peak * (1 - trail)``. None = no data.
    """
    params, ref = _arm_params(arm), num(entry)
    if not params or ref <= 0:
        return None
    try:
        tp = ref * (1 + float(params["tp"] if take_profit is None else take_profit))
        sl = ref * (1 - float(params["sl"]))
    except (KeyError, TypeError, ValueError):
        return None
    trail_stop = None
    peak = num(peak)
    if peak >= tp and params.get("trail") is not None:
        try:
            trail_stop = peak * (1 - float(params["trail"]))
        except (TypeError, ValueError):
            trail_stop = None
    return dict(tp=tp, sl=sl, trail_stop=trail_stop)


def trail_candles(trail, bucket=60):
    """Bot price trail [[ts, price], ...] -> minute candles [ts, o, h, l, c, 0] for the chart."""
    out = {}
    for point in trail or []:
        try:
            t, price = int(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not (price > 0 and math.isfinite(price)):
            continue
        k = t // bucket * bucket
        c = out.get(k)
        if c is None:
            out[k] = [k, price, price, price, price, 0.0]
        else:
            c[2], c[3], c[4] = max(c[2], price), min(c[3], price), price
    return [out[k] for k in sorted(out)]


_STATE_CACHE = {}              # include_copy -> (time, JSON); refreshes from several tabs count once
_STATE_CACHE_LOCK = threading.Lock()
STATE_CACHE_TTL = 2.0
STATE_TRADES_SHOWN = 200       # the table shows the newest; statistics (n, win, pnl) computed from the whole


def state_json(include_copy=False):
    now = time.time()
    with _STATE_CACHE_LOCK:
        hit = _STATE_CACHE.get(include_copy)
        if hit and now - hit[0] < STATE_CACHE_TTL:
            return hit[1]
        snap = snapshot(include_copy)
        snap["paper"]["trades"] = snap["paper"]["trades"][:STATE_TRADES_SHOWN]
        if snap.get("copy_trading") is None:
            snap.pop("copy_trading", None)         # no key = the dashboard keeps the previous copy data
        body = json.dumps(snap, ensure_ascii=False)
        _STATE_CACHE[include_copy] = (time.time(), body)
        return body


def _fx_payload():
    return fx.get_rates()


def _shadow_payload():
    rows = shadow.load_rows(path(shadow.SHADOW_FILE))
    return dict(shadow.summarize(rows), recent=rows[-20:])


def _stage_file():
    return config_get("DEX_LIVE_STAGE_FILE", "") or os.path.join(
        os.path.dirname(path(STATE_FILE)), "dex_live_stage.json")


def _live_readiness(state, mode, wallet):
    """Configuration diagnostics without reading the key and without RPC connections."""
    blockers = []
    if not GUI_AUTH_TOKEN:
        blockers.append("No dashboard authentication. Do not enter a private key.")
    if live_gate.emergency_stopped():
        blockers.append("LIVE buying was emergency-paused on the server.")
    elif not live_gate.live_entries_allowed():
        blockers.append("New purchases blocked in the code until L3 approval.")
    if not wallet:
        blockers.append("No trading wallet configuration.")
    if mode != "live" or config_get("LIVE_CONFIRM", "").upper() != "YES":
        blockers.append("LIVE mode was not confirmed.")
    if config_get("LIVE_STAGE", "").strip() in ("", "0"):
        blockers.append("Stage limits are disabled.")
    if not config_get("LIVE_ARM", "").strip():
        blockers.append("No single strategy was chosen for the first stage.")
    if not isinstance(state.get("pos"), dict):
        blockers.append("No current state file.")
    elif state.get("live_review") or any(p.get("sell_unresolved") for p in state["pos"].values() if p.get("real")):
        blockers.append("Check the unsettled trades.")
    if state.get("halted") or state.get("recovery_required"):
        blockers.append("The bot paused trading or needs a state recovery.")
    return dict(blockers=blockers, authenticated=bool(GUI_AUTH_TOKEN),
                stopped=live_gate.emergency_stopped(),
                max_open=num(config_get("LIVE_MAX_OPEN", "2")),
                daily_loss=num(config_get("MAX_DAILY_LOSS_SOL", "0.10")))


def _stage_payload():
    if config_get("LIVE_STAGE", "").strip() in ("", "0"):
        return {"enabled": False}
    st = live_stage.StageState(_stage_file())
    return dict(enabled=True, stage=st.stage, caps=live_stage.STAGES[st.stage]._asdict(),
                clean_streak=st.clean_streak, clean_needed=live_stage.CLEAN_TRADES_FOR_PROMOTION,
                top_stage=st.stage >= max(live_stage.STAGES),
                promotion_suggested=st.promotion_suggested())


def _promote_stage():
    """Promotion confirmation by a human; the bot will pick up the new stage on the next start."""
    if not _stage_payload()["enabled"]:
        return {"ok": False, "stage": 0, "msg": "stage ladder disabled (LIVE_STAGE)"}
    st = live_stage.StageState(_stage_file())
    ok = st.confirm_promotion()
    if ok:
        st.save()
    return {"ok": ok, "stage": st.stage,
            "msg": "stage raised; will start working after the bot restarts" if ok
            else "promotion is not suggested now"}


def snapshot(include_copy=True):
    state = read_json(STATE_FILE, {}) or {}
    positions, now = [], time.time()
    for key, p in (state.get("pos") or {}).items():
        entry, last = num(p.get("entry")) or num(p.get("ref")), num(p.get("last_price"))
        awaiting_price = bool(p.get("awaiting_price"))
        arm = p.get("arm") or key.rsplit("|", 1)[-1]
        max_min = None if p.get("real") else _arm_params(arm).get("max_min")
        delay = max(0, now - num(p["t0"]) - max_min * 60) if max_min and p.get("t0") else 0
        pnl = (last / entry - 1) * 100 if entry > 0 and last > 0 and not awaiting_price else None
        positions.append(dict(
            arm=p.get("arm") or key.rsplit("|", 1)[-1],
            name=p.get("name") or "?",
            entry=entry, last=last or None, awaiting_price=awaiting_price,
            overdue_sec=int(delay), wait_reason=p.get("wait_reason") if awaiting_price else None,
            pnl_pct=round(pnl, 2) if pnl is not None else None,
            age_min=round((now - num(p.get("t0"))) / 60, 1) if p.get("t0") else None,
            real=bool(p.get("real")),
            sol_in=p.get("sol_in"),
            mint=p.get("mint"),
            pool=p.get("pool") or key.split("|", 1)[0],
            entry_ts=num(p.get("t0")) or None,
            # LIVE computes exits in SOL (live_tick), so TP/SL lines for paper only.
            levels=None if p.get("real") else exit_levels(
                p.get("arm") or key.rsplit("|", 1)[-1], entry, p.get("peak"),
                take_profit=p.get("paper_tp")),
            candles=trail_candles(p.get("trail")),
        ))
    positions.sort(key=lambda x: (not x["real"], -(x["age_min"] or 0)))

    paper_rows, paper_errors = read_paper_rows()
    paper = [paper_row(_r, trade_id=(_r.get("trade_id") or _r["_ordinal"]))
             for _r in paper_rows]
    live = [live_row(r) for r in read_live_rows() if r.get("arm")]
    paper.sort(key=lambda trade: trade["ts"], reverse=True)
    live.sort(key=lambda trade: trade["ts"], reverse=True)
    pnls = [r["pnl_pct"] for r in paper]
    total_pnl = sum(r["pnl_usd"] for r in paper)
    day0 = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))  # midnight server time
    today_pnl = sum(r["pnl_usd"] for r in paper if num(r["ts"]) >= day0)
    demo_start = num(config_get("DEMO_START_USD", "1000"))
    trade_usd = num(config_get("TRADE_USD", "10"))
    # Open positions reserve capital immediately - the money "disappear" on entry,
    # and come back (with PnL) only after the close.
    open_cost = sum(num(trade_usd if p.get("usd") is None else p["usd"])
                    for p in (state.get("pos") or {}).values()
                    if not p.get("real"))
    deposited = paper_wallet.deposits_total(paper_wallet.wallet_file(path(STATE_FILE)))
    balance_pnl = total_pnl
    try:
        from ml.ml_base.trade_repository import SqliteTradeRepository, default_ledger_path
        ledger_path = default_ledger_path()
        if ledger_path.is_file():
            with SqliteTradeRepository(ledger_path, read_only=True) as repo:
                balance_pnl = repo.paper_realized_pnl()
    except Exception as exc:
        paper_errors.append(f"ledger balance unavailable: {exc}")
    cash = paper_wallet.free_cash(demo_start, deposited, open_cost, balance_pnl)
    paper_sum = dict(
        deposited_usd=round(deposited, 2),
        n=len(paper),
        win=round(100 * sum(1 for x in pnls if x > 0) / len(pnls), 1) if pnls else None,
        pnl_usd=round(total_pnl, 2),
        lifetime_pnl_usd=round(balance_pnl, 2),
        equity_usd=round(cash, 2),
        cash_usd=round(cash, 2),
        open_cost_usd=round(open_cost, 2),
        start_usd=demo_start,
        today_pnl_usd=round(today_pnl, 2),
        # Return on the whole deposited capital, not only the starting balance.
        return_pct=(round(balance_pnl / (demo_start + deposited) * 100, 2)
                    if demo_start + deposited > 0 else None),
        invalid_rows=len(paper_errors),
        trades=paper,
    )

    if _HAVE_MEMORY and memory is not None:
        mem = memory.snapshot()
    else:
        mem = read_json(MEMORY_FILE, {}) or {}
    lessons = []
    for key, v in (mem.get("lessons") or {}).items():
        kind, ttl = v.get("kind"), num(v.get("ttl"))
        if kind not in ("warn", "pattern") or (ttl and ttl < now):
            continue
        n = int(num(v.get("n")))
        lessons.append(dict(
            kind=kind, key=key, n=n, shock=bool(v.get("shock")),
            win=round(100 * num(v.get("wins")) / max(n, 1), 1),
            avg=round(num(v.get("pnl_sum")) / max(n, 1), 1),
            ema=round(100 * num(v.get("ema_win")), 1) if v.get("ema_win") is not None else None,
            ttl_d=round((ttl - now) / 86400, 1) if ttl else None,
        ))
    lessons.sort(key=lambda x: (x["kind"] != "warn", -x["n"]))

    try:
        state_age = round(now - os.stat(path(STATE_FILE)).st_mtime)
    except OSError:
        state_age = None

    if BOT.running():
        status, pid, ext = "running", BOT.proc.pid, None
    else:
        pids = external_pids()
        status, pid, ext = ("external", None, pids[0]) if pids else ("stopped", None, None)

    mode = config_get("LIVE_MODE", "quote").strip().lower().replace("off", "quote")
    rpc = config_get("SOLANA_RPC", SETUP.PUBLIC_RPC)
    wallet_path = config_get("SOLANA_KEYPAIR_PATH", "")
    wallet_b58 = config_get("WALLET_PRIVATE_KEY", "")
    configured = os.path.exists(ENV_FILE)
    config = dict(
        configured=configured,
        rpc_mode="public" if rpc in ("", SETUP.PUBLIC_RPC) else "custom",
        rpc_label="public" if rpc in ("", SETUP.PUBLIC_RPC) else "custom",
        wallet=os.path.basename(wallet_path) if wallet_path else ("base58" if wallet_b58 else ""),
        jupiter=bool(config_get("JUPITER_API_KEY", "")),
        dexscreener=bool(config_get("DEXSCREENER_API_KEY", "")),
        rugcheck=bool(config_get("RUGCHECK_API_KEY", "")),
        gmgn_custom=bool(config_get("GMGN_API_KEY", "")),
        gmgn_enabled=gmgn.available(),
        min_age=config_get("MIN_AGE_MIN", "10"),
        min_liq=config_get("MIN_LIQ", "15000"),
        scan_sec=config_get("SCAN_SEC", "150"),
        max_risk_mult=config_get("MAX_RISK_MULT", "2.0"),
        max_position_usd=config_get("MAX_POSITION_USD", "100"),
        x_verify_required=config_get("X_VERIFY_REQUIRED", "false").lower() in ("1", "true", "yes"),
        x_api_configured=bool(config_get("X_BEARER_TOKEN", "")),
        ai_mode=config_get("AI_MODE", "off"),
        ai_configured=bool(config_get("AI_ADVISOR_URL", "") and config_get("AI_ADVISOR_KEY", "") and config_get("AI_ADVISOR_MODEL", "")),
        ai_url=config_get("AI_ADVISOR_URL", ""),
        ai_model=config_get("AI_ADVISOR_MODEL", ""),
    )

    onchain = _onchain_payload()
    wallet = _wallet_payload()
    watched_wallets = _watchlist_payload()
    watched_wallets["discovery"] = state.get("wallet_discovery") or {}
    watched_wallets["sources"] = config_get("SCAN_SOURCES", "geckoterminal,dexscreener_boosts")
    copy_trading = _copy_trading_payload() if include_copy else None
    rpc_health = RPC_MANAGER.health_snapshot() if RPC_MANAGER is not None else {
        "active": None, "active_label": "not configured", "failover_count": 0, "providers": []
    }

    provider_health = _provider_health_payload(rpc_health)

    if _HAVE_SCAN_EVENTS and scanner_summary is not None:
        try:
            scanner = scanner_summary()
        except Exception:
            scanner = {"available": False, "reason": "scanner data unavailable", "stale": True}
    else:
        scanner = {"available": False, "reason": "scanner module unavailable", "stale": True}

    strategy_intelligence = _strategy_intelligence_payload() if _HAVE_STRATEGY_INTEL else {"available": False}

    return dict(
        now=now, mode=mode, trade_usd=num(config_get("TRADE_USD", "10")),
        trade_sol=num(config_get("TRADE_SOL", "0.05")),
        status=status, pid=pid, ext_pid=ext,
        state_age=state_age, champion=champion_from(paper[::-1]),     # the engine expects from the oldest
        live_net=round(num(state.get("live_net")), 6),
        fx=_fx_payload(), stage=_stage_payload(), shadow=_shadow_payload(),
        positions=positions, paper=paper_sum,
        live=dict(trades=live),
        memory=lessons[:40], logs=list(BOT.logs),
        configured=configured, config=config,
        live_readiness=_live_readiness(state, mode, bool(wallet_path or wallet_b58)),
        wallet=wallet, onchain=onchain, watched_wallets=watched_wallets,
        copy_trading=copy_trading, rpc_health=rpc_health, provider_health=provider_health,
        scanner=scanner, strategy_intelligence=strategy_intelligence,
    )


def _onchain_payload() -> dict:
    """On-chain intelligence data (Stage 9) - read-only."""
    if not _HAVE_ONCHAIN:
        return {"available": False}
    try:
        summ = onchain_summary() or {}
        latest = None
        # The latest meeting, if we have a snapshot - without an address there is nothing to
        # to search, so we show only an aggregated summary.
        return {"available": True, **summ}
    except Exception:  # pragma: no cover - must not break the dashboard
        return {"available": False}


def _json_list(value) -> list:
    """Decode persisted JSON-list fields without taking down the dashboard."""
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        result = json.loads(value)
        return result if isinstance(result, list) else []
    except (TypeError, ValueError):
        return []


def _valid_solana_address(address: str) -> bool:
    address = str(address or "").strip()
    alphabet = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
    return 32 <= len(address) <= 44 and set(address) <= alphabet


def _wallets_list_payload() -> dict:
    """List tracked wallets (C2) with status, last poll age, holdings count."""
    if not _HAVE_WATCHLIST:
        return {"available": False, "wallets": []}
    try:
        rows = CopyWatchlist().get_entries()
    except Exception:
        return {"available": False, "wallets": []}
    out = []
    now = time.time()
    for row in rows or []:
        addr = row.get("address")
        latest = None
        try:
            latest = latest_wallet_snapshot(addr) if _HAVE_ONCHAIN else None
        except Exception:
            latest = None
        holdings = []
        if isinstance(latest, dict):
            holdings = _json_list(latest.get("holdings_json"))
        baseline_age = None
        try:
            if wallet_baseline_age is not None:
                baseline_age = wallet_baseline_age(addr, now=now)
        except Exception:
            baseline_age = None
        if isinstance(latest, dict) and latest.get("ts") is not None:
            try:
                last_poll_age = max(0.0, now - float(latest.get("ts")))
            except (TypeError, ValueError):
                last_poll_age = None
        else:
            last_poll_age = None
        # status
        if not isinstance(latest, dict):
            status = "no_baseline"
        elif baseline_age is not None and not is_baseline_fresh(addr, max_age_sec=300.0, now=now):
            status = "stale"
        else:
            status = "baselined"
        # error if snapshot confidence unknown and no holdings? keep simple
        if isinstance(latest, dict) and latest.get("confidence") == "unknown" and not holdings:
            status = "error"
        out.append({
            "address": addr,
            "label": row.get("label"),
            "enabled": bool(row.get("enabled")),
            "added_at": row.get("added_at"),
            "note": row.get("note"),
            "status": status,
            "last_poll_age_sec": last_poll_age,
            "last_poll_age": last_poll_age,
            "baseline_age_sec": baseline_age,
            "holdings_count": len(holdings),
            "holdings": len(holdings),
            "pnl_24h_usd": (latest.get("pnl_24h_usd") if isinstance(latest, dict) else None),
            "confidence": (latest.get("confidence") if isinstance(latest, dict) else None),
        })
    return {"available": True, "wallets": out, "count": len(out)}


def _wallet_detail_payload(address: str) -> dict:
    if not _valid_solana_address(address):
        return {"available": False, "msg": "invalid address"}
    latest = None
    try:
        if _HAVE_ONCHAIN:
            latest = latest_wallet_snapshot(address)
    except Exception:
        latest = None
    holdings = []
    if isinstance(latest, dict):
        holdings = _json_list(latest.get("holdings_json"))
    pnl = None
    if isinstance(latest, dict):
        pnl = latest.get("pnl_24h_usd")
    return {
        "available": True,
        "address": address,
        "status": "baselined" if isinstance(latest, dict) else "no_baseline",
        "holdings": holdings,
        "recent_activity": [],
        "pnl_24h_usd": pnl,
        "pnl_7d_usd": (latest.get("pnl_7d_usd") if isinstance(latest, dict) else None),
        "win_rate": (latest.get("win_rate") if isinstance(latest, dict) else None),
        "confidence": (latest.get("confidence") if isinstance(latest, dict) else None),
        "last_ts": (latest.get("ts") if isinstance(latest, dict) else None),
        "baseline_age_sec": (wallet_baseline_age(address) if wallet_baseline_age is not None else None),
    }


def _wallet_payload() -> dict:
    """Wallet tracking data (Stage 10) - read-only."""
    if not _HAVE_ONCHAIN or not WALLET_ADDRESS:
        return {"available": False, "address": WALLET_ADDRESS}
    try:
        summ = wallet_summary() or {}
        latest = latest_wallet_snapshot(WALLET_ADDRESS) or {}
        return {
            "available": True,
            "address": WALLET_ADDRESS,
            "total": summ.get("total", 0),
            "balance_native": latest.get("balance_native"),
            "balance_usd": latest.get("balance_usd"),
            "holding_count": latest.get("holding_count"),
            "pnl_24h_usd": latest.get("pnl_24h_usd"),
            "win_rate": latest.get("win_rate"),
            "tx_count_24h": latest.get("tx_count_24h"),
            "confidence": latest.get("confidence"),
            "holdings": _json_list(latest.get("holdings_json")),
        }
    except Exception:  # pragma: no cover - must not break the dashboard
        return {"available": False, "address": WALLET_ADDRESS}


def _watchlist_payload() -> dict:
    """Read-only list of wallet addresses managed from the dashboard."""
    if not _HAVE_WATCHLIST:
        return {"available": False, "wallets": []}
    try:
        rows = CopyWatchlist().get_entries()
        return {"available": True, "wallets": rows}
    except Exception:
        return {"available": False, "wallets": []}


def _copy_trading_payload() -> dict:
    """Read-only copy-trading signal summary (Stage 11) - only advisory data."""
    if not _HAVE_WATCHLIST or CopyWatchlist is None:
        return {"available": False}
    try:
        # Reuse CopyWatchlist which is already imported for the dashboard.
        # Access the underlying CopyTrading module directly for summary.
        from ml.ml_base.copy_trading import (copy_summary, list_copy_signals,
                                            consensus_signals)
        summ = copy_summary() or {}
        signals = list_copy_signals(limit=50) or []
        watched = CopyWatchlist().get_entries()
        consensus = []
        try:
            consensus = consensus_signals(window_sec=300.0, min_wallets=2)
        except Exception:
            consensus = []
        from ml.ml_base.copy_trading import (
            get_copy_module_status, copy_observability_snapshot,
            list_copy_decisions,
        )
        module = get_copy_module_status()
        metrics = copy_observability_snapshot()
        decisions = list_copy_decisions(limit=100) or []
        paper = {"available": False, "positions": [], "summary": None}
        try:
            from ml.ml_base.copy_paper import PaperPositionManager
            pm = PaperPositionManager()
            paper = {"available": True, "positions": pm.positions(),
                     "fills": pm.fills(limit=100), "summary": pm.summary()}
        except Exception:
            pass
        jupiter = {"available": False, "status": "UNKNOWN"}
        try:
            from ml.ml_base.jupiter_quote import JupiterQuoteAdapter
            jh = JupiterQuoteAdapter().health()
            jupiter = {"available": True,
                       "status": "OK" if jh.get("last_status") == "OK" else "DEGRADED",
                       "detail": jh}
        except Exception:
            pass
        latest = signals[0] if signals else None
        observed_at = latest.get("observed_at") or latest.get("ts") if latest else None
        lag = None
        if observed_at:
            try:
                lag = max(0.0, time.time() - float(observed_at))
            except (TypeError, ValueError):
                lag = None
        return {
            "available": True,
            "summary": summ,
            "signals": signals,
            "watched": watched,
            "consensus": consensus,
            "paper": True,
            "module_status": module,
            "mode": "PAPER",
            "live_status": "LIVE_DISABLED",
            "paper_positions": paper,
            "decisions": decisions,
            "jupiter": jupiter,
            "metrics": metrics,
            "last_event_lag_sec": lag,
            "activity": signals,
            "controls": {
                "can_enable_live": False,
                "reason": "LIVE requires separate manual activation and reviewed key management",
            },
        }
    except Exception:  # pragma: no cover - must not break the panel
        return {"available": False}


def _provider_health_payload(rpc_health: dict = None) -> dict:
    """Provider health panel (C4/D1): RPC, market data, wallet data."""
    if rpc_health is None:
        rpc_health = RPC_MANAGER.health_snapshot() if RPC_MANAGER is not None else {
            "active": None, "active_label": "not configured", "failover_count": 0, "providers": []
        }
    out = {"rpc": rpc_health, "market_data": {}, "wallet_data": {}}
    out["capabilities"] = {
        "solana_rpc": {
            "status": "OK" if (rpc_health.get("providers") and any(p.get("status") == "healthy" for p in rpc_health.get("providers", []))) else ("DOWN" if rpc_health.get("providers") else "UNKNOWN"),
            "active": rpc_health.get("active"),
            "failover_count": rpc_health.get("failover_count", 0),
        },
    }
    try:
        if _HAVE_ONCHAIN and onchain_summary is not None:
            summ = onchain_summary() or {}
            out["market_data"] = {
                "available": True,
                "last_success": summ.get("last_success"),
                "last_error": "provider request failed" if summ.get("last_error") else None,
                "stale": bool(summ.get("stale", False)),
            }
        else:
            out["market_data"] = {"available": False, "stale": True}
    except Exception:
        out["market_data"] = {"available": False, "stale": True}
    try:
        if _HAVE_ONCHAIN and WALLET_ADDRESS:
            latest = latest_wallet_snapshot(WALLET_ADDRESS)
            if isinstance(latest, dict) and latest.get("ts") is not None:
                age = max(0.0, time.time() - float(latest.get("ts")))
                out["wallet_data"] = {
                    "available": True,
                    "last_success": latest.get("ts"),
                    "last_poll_age_sec": age,
                    "stale": age > 300.0,
                }
            else:
                out["wallet_data"] = {"available": False, "stale": True}
        else:
            out["wallet_data"] = {"available": False, "stale": True}
    except Exception:
        out["wallet_data"] = {"available": False, "stale": True}
    return out


def _scanner_events_for_mint(mint: str) -> list:
    if not mint or not _HAVE_SCAN_EVENTS or query_scan_events is None:
        return []
    try:
        events = query_scan_events(limit=200, stage="all", q=str(mint), before=None)
    except Exception:
        return []
    out = []
    for ev in events or []:
        if str(ev.get("mint") or "") == str(mint) or str(ev.get("pool") or "") == str(mint):
            out.append(ev)
    return out[:200]


def _copy_signals_for_token(token_or_mint: str) -> list:
    try:
        from ml.ml_base.copy_trading import list_copy_signals
    except Exception:
        return []
    try:
        sigs = list_copy_signals(limit=1000)
    except Exception:
        return []
    out = []
    for sig in sigs or []:
        if str(sig.get("token") or "") in (str(token_or_mint),) or str(sig.get("pool") or "") == str(token_or_mint):
            out.append(sig)
    return out


def _token_detail_payload(mint=None, pool=None, **kwargs):
    if mint is None:
        mint = kwargs.get("mint") or kwargs.get("address") or kwargs.get("token")
    if pool is None:
        pool = kwargs.get("pool")
    mint = str(mint or "").strip()
    if not _valid_base58(mint):
        return {"ok": False, "msg": "invalid mint (base58, 32–44 characters)", "available": False}
    pool = str(pool or "").strip() or None

    state = read_json(STATE_FILE, {}) or {}
    positions = []
    for key, pos in (state.get("pos") or {}).items():
        if str(pos.get("mint") or "") == mint:
            positions.append({"id": key, **pos})
    if not pool and positions:
        pool = positions[0].get("pool")
    if not pool:
        evs = _scanner_events_for_mint(mint)
        for ev in evs:
            if ev.get("pool"):
                pool = ev.get("pool")
                break

    events = _scanner_events_for_mint(mint)
    latest_event = events[0] if events else None
    security = "UNKNOWN"
    for ev in events:
        if ev.get("security"):
            security = ev.get("security")
            break
    market_data = None
    if latest_event:
        market_data = {
            "source": latest_event.get("source") or latest_event.get("_source"),
            "price": latest_event.get("price"),
            "liq_usd": latest_event.get("liq_usd"),
            "vol_5m": latest_event.get("vol_5m"),
            "txns": latest_event.get("txns"),
            "age_min": latest_event.get("age_min"),
            "ts": latest_event.get("ts"),
        }
    if market_data and market_data.get("ts"):
        try:
            market_data["age_sec"] = round(time.time() - float(market_data["ts"]))
        except (TypeError, ValueError):
            market_data["age_sec"] = None

    copy_signals = _copy_signals_for_token(mint)
    try:
        from ml.ml_base.copy_trading import consensus_signals
        consensus = [c for c in (consensus_signals() or []) if str(c.get("token")) == mint]
    except Exception:
        consensus = []

    chart = None
    if pool:
        try:
            chart = fetch_ohlcv(mint=mint, pool=pool)
        except Exception:
            chart = {"candles": [], "stale": True, "error": "chart unavailable"}

    return {
        "available": True,
        "identity": {
            "mint": mint,
            "pool": pool,
            "name": (positions[0].get("name") if positions else (latest_event.get("symbol") if latest_event else None)),
        },
        "market_data": market_data or {"available": False, "stale": True},
        "security": security,
        "security_status": security,
        "positions": positions,
        "scanner_timeline": events,
        "tracked_wallet_activity": copy_signals,
        "consensus": consensus,
        "chart": chart,
    }


def _position_detail_payload(position_id=None, **kwargs):
    if position_id is None:
        position_id = kwargs.get("id") or kwargs.get("position_id") or kwargs.get("position")
    position_id = str(position_id or "").strip()
    if not position_id:
        return {"ok": False, "msg": "no position id", "available": False}
    state = read_json(STATE_FILE, {}) or {}
    pos = (state.get("pos") or {}).get(position_id)
    if not isinstance(pos, dict):
        # Try pool|arm reconstruction from query params.
        pool = kwargs.get("pool")
        arm = kwargs.get("arm")
        if pool and arm:
            position_id = f"{pool}|{arm}"
            pos = (state.get("pos") or {}).get(position_id)
    if not isinstance(pos, dict):
        return {"ok": False, "msg": "position not found", "available": False, "id": position_id}

    mint = pos.get("mint")
    pool = pos.get("pool")
    trades = []
    try:
        for r in read_paper_rows()[0]:
            if str(r.get("mint") or "") == str(mint or "") and str(r.get("arm") or "") == str(pos.get("arm") or ""):
                trades.append(r)
    except Exception:
        trades = []
    chart = None
    if mint and pool:
        try:
            chart = fetch_ohlcv(mint=mint, pool=pool)
        except Exception:
            chart = {"candles": [], "stale": True, "error": "chart unavailable"}

    entry_marker = None
    if pos.get("entry") is not None:
        entry_marker = {"price": pos.get("entry"), "ts": pos.get("entry_ts") or pos.get("ts")}
    exit_markers = []
    for tr in trades:
        exit_markers.append({"price": tr.get("exit") or tr.get("price"), "ts": tr.get("ts"), "reason": tr.get("reason")})

    return {
        "available": True,
        "id": position_id,
        "position": pos,
        "identity": {"mint": mint, "pool": pool, "arm": pos.get("arm"), "name": pos.get("name")},
        "chart": chart,
        "entry_marker": entry_marker,
        "exit_markers": exit_markers,
        "execution_history": trades,
        "valuation_history": [],
        "risk_checks": pos.get("risk") or {},
        "provider_gaps": [],
        "fees": None,
        "slippage": None,
        "fees_status": "unknown",
        "slippage_status": "unknown",
    }


def _stats_payload(mode="paper", day=None):
    """Daily report from the trade history: list of days + details of a single day (server local time)."""
    live = mode == "live"                  # LIVE settles in SOL and has no pnl_usd
    rows = read_live_rows() if live else read_paper_rows()[0]
    pnl_key, digits = ("pnl_sol", 6) if live else ("pnl_usd", 2)
    money = lambda v: round(v, digits)
    days, by_day = {}, {}
    for r in rows:
        try:
            ts, pnl = float(r.get("ts")), float(r.get(pnl_key) or 0)
        except (TypeError, ValueError):
            continue
        if not r.get("arm"):
            continue
        d = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        by_day.setdefault(d, []).append((ts, pnl, r))
    for d, t in by_day.items():
        days[d] = {"day": d, "trades": len(t), "pnl": money(sum(x[1] for x in t)),
                   "win_rate": round(100 * sum(1 for x in t if x[1] > 0) / len(t), 1)}
    out = {"mode": mode, "unit": "SOL" if live else "USD", "days": [days[d] for d in sorted(days)], "detail": None, "months": [], "weeks": []}
    for key, fmt in (("months", "%Y-%m"), ("weeks", "%G-W%V")):
        g = {}
        for d, t in by_day.items():
            k = datetime.strptime(d, "%Y-%m-%d").strftime(fmt)
            g.setdefault(k, []).extend(t)
        out[key] = [{"period": k, "trades": len(t), "pnl": money(sum(x[1] for x in t)),
                     "win_rate": round(100 * sum(1 for x in t if x[1] > 0) / len(t), 1),
                     "days": sum(1 for d in by_day if datetime.strptime(d, "%Y-%m-%d").strftime(fmt) == k)}
                    for k, t in sorted(g.items())]
    day = day if day in by_day else (max(by_day) if by_day else None)
    if not day:
        return out
    t = sorted(by_day[day], key=lambda x: x[0])
    cum, curve, hours, arms, reasons = 0.0, [], [0.0] * 24, {}, {}
    for ts, pnl, r in t:
        cum += pnl
        curve.append({"ts": ts, "cum": money(cum)})
        hours[datetime.fromtimestamp(ts).hour] += pnl
        a = arms.setdefault(r["arm"], {"arm": r["arm"], "trades": 0, "pnl": 0.0, "wins": 0})
        a["trades"] += 1; a["pnl"] += pnl; a["wins"] += pnl > 0
        k = r.get("reason") or "?"
        q = reasons.setdefault(k, {"reason": k, "trades": 0, "pnl": 0.0})
        q["trades"] += 1; q["pnl"] += pnl
    pnls = [x[1] for x in t]
    holds = [float(x[2]["hold_min"]) for x in t if x[2].get("hold_min") not in (None, "")]
    peak, dd = 0.0, 0.0
    for c in curve:
        peak = max(peak, c["cum"]); dd = min(dd, c["cum"] - peak)
    wins = [p for p in pnls if p > 0]; losses = [p for p in pnls if p <= 0]
    best = max(t, key=lambda x: x[1]); worst = min(t, key=lambda x: x[1])
    brief = lambda x: {"name": x[2].get("name"), "arm": x[2].get("arm"), "pnl": money(x[1])}
    out["detail"] = {
        "day": day, "trades": len(t), "pnl": money(sum(pnls)),
        "win_rate": round(100 * len(wins) / len(t), 1), "wins": len(wins), "losses": len(losses),
        "avg_win": money(sum(wins) / len(wins)) if wins else None,
        "avg_loss": money(sum(losses) / len(losses)) if losses else None,
        "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
        "max_drawdown": money(dd), "avg_hold_min": round(sum(holds) / len(holds), 1) if holds else None,
        "best": brief(best), "worst": brief(worst), "curve": curve,
        "hours": [money(h) for h in hours],
        "arms": sorted(({**a, "pnl": money(a["pnl"])} for a in arms.values()), key=lambda a: -a["pnl"]),
        "reasons": sorted(({**q, "pnl": money(q["pnl"])} for q in reasons.values()), key=lambda q: -q["trades"]),
    }
    return out


def _trade_history_payload(filters=None, **kwargs):
    if isinstance(filters, dict):
        kwargs = {**filters, **kwargs}
    limit = int(kwargs.get("limit", 100) or 100)
    limit = max(1, min(limit, 200))
    offset = int(kwargs.get("offset", 0) or 0)
    if offset < 0:
        offset = 0
    date_from = kwargs.get("date_from") or kwargs.get("from") or kwargs.get("start")
    date_to = kwargs.get("date_to") or kwargs.get("to") or kwargs.get("end")
    token = kwargs.get("token") or kwargs.get("mint")
    strategy = kwargs.get("strategy") or kwargs.get("arm")
    outcome = kwargs.get("outcome")
    mode = (kwargs.get("mode") or "paper").lower()

    def _ts(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    if mode != "live":
        rows, paper_errors = read_paper_rows()
    else:
        rows, paper_errors = [r for r in read_live_rows() if r.get("arm")], []
    out = []
    for idx, r in enumerate(rows):
        if not r.get("arm"):
            continue
        ts = _ts(r.get("ts"))
        if date_from is not None:
            dft = _ts(date_from)
            if dft is not None and (ts is None or ts < dft):
                continue
        if date_to is not None:
            dto = _ts(date_to)
            if dto is not None and (ts is None or ts > dto):
                continue
        if token and str(r.get("mint") or "") != str(token) and str(r.get("name") or "") != str(token):
            continue
        if strategy and str(r.get("arm") or "") != str(strategy):
            continue
        if outcome == "win" and not (float(r.get("pnl_pct") or 0) > 0):
            continue
        if outcome == "loss" and not (float(r.get("pnl_pct") or 0) <= 0):
            continue
        out.append({
            "trade_id": r.get("trade_id") or r.get("_ordinal") or (idx + 1),
            "position_id": f"{r.get('pool')}|{r.get('arm')}" if r.get("pool") else None,
            "entry_time": r.get("entry_ts"),
            "exit_time": r.get("ts"),
            "entry_price": r.get("entry_price"),
            "exit_price": r.get("exit_price"),
            "quantity": r.get("qty"),
            "size_usd": r.get("usd"),
            "pool": r.get("pool"),
            "fees": None,
            "realized_pnl": r.get("pnl_usd"),
            "realized_pnl_pct": r.get("pnl_pct"),
            "reason": r.get("reason"),
            "arm": r.get("arm"),
            "mint": r.get("mint"),
            "name": r.get("name"),
            "hold_min": r.get("hold_min"),
            "fees_status": "unknown",
            "slippage_status": "unknown",
            "raw": r,
        })

    # Newest first (exit_time descending), only then pagination.
    # The sort is stable, so trades with the same time keep the file order.
    out.sort(key=lambda t: _ts(t.get("exit_time")) or 0.0, reverse=True)
    total = len(out)
    page = out[offset:offset + limit]
    total_pnl = sum(float(r.get("realized_pnl") or 0) for r in out)
    wins = sum(1 for r in out if float(r.get("realized_pnl_pct") or 0) > 0)
    return {
        "available": True,
        "mode": mode,
        "filters": {
            "date_from": date_from, "date_to": date_to, "token": token,
            "strategy": strategy, "outcome": outcome,
        },
        "pagination": {"limit": limit, "offset": offset, "total": total, "capped": total > 200},
        "trades": page,
        "totals": {
            "count": total,
            "realized_pnl": round(total_pnl, 6),
            "win_rate": round(100 * wins / total, 1) if total else None,
        },
        "invalid_rows": len(paper_errors),
    }


def _trade_chart_payload(trade_id=None, mode="paper", interval=None, limit=None, before=None, mint=None, ts=None, **kwargs):
    """Read-only chart payload for a closed paper/LIVE trade."""
    if isinstance(trade_id, dict):
        kwargs = {**trade_id, **kwargs}
        trade_id = kwargs.pop("trade_id", None)
    mode = str(kwargs.get("mode", mode) or mode or "paper").lower()
    rows = read_paper_rows()[0] if mode != "live" else read_live_rows()
    selected = None
    # Resolve by durable trade_id first.
    if trade_id is not None:
        tid_str = str(trade_id).strip()
        for i, r in enumerate(rows):
            if str(r.get("trade_id") or "").strip() == tid_str and tid_str != "":
                selected = i
                break
        # Legacy fallback: old CSV rows without trade_id may be addressed by 1-based row number.
        if selected is None:
            try:
                ti = int(trade_id)
            except (TypeError, ValueError):
                ti = None
            if ti is not None:
                for i, r in enumerate(rows):
                    if str(r.get("trade_id") or "").strip() == "" and r.get("_ordinal", i + 1) == ti:
                        selected = i
                        break
    # Resolve by mint + exit ts.
    if selected is None and (mint or ts is not None):
        for i, r in enumerate(rows):
            if mint and str(r.get("mint") or "") != str(mint):
                continue
            if ts is not None and str(r.get("ts") or "") != str(ts):
                continue
            selected = i
            break
    # Resolve by mint only (latest).
    if selected is None and mint:
        for i in range(len(rows) - 1, -1, -1):
            if str(rows[i].get("mint") or "") == str(mint):
                selected = i
                break
    if selected is None:
        return {"available": False, "msg": "no trades", "mode": mode}

    r = rows[selected]
    tid = r.get("trade_id") or (selected + 1)
    def _ts(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    def _num(v):
        try:
            x = float(v)
            return x if x == x and abs(x) != float("inf") else None
        except (TypeError, ValueError):
            return None

    exit_ts = _ts(r.get("ts") or r.get("exit_ts") or r.get("exit_time"))
    entry_ts = _ts(r.get("entry_ts") or r.get("entry_time") or r.get("t0"))
    if entry_ts is None and exit_ts is not None:
        hm = _num(r.get("hold_min"))
        if hm is not None:
            entry_ts = exit_ts - hm * 60.0
    entry_price = _num(r.get("entry_price") or r.get("entry") or r.get("ref"))
    exit_price = _num(r.get("exit_price") or r.get("exit") or r.get("price"))
    qty = _num(r.get("qty") or r.get("quantity"))
    size_usd = _num(r.get("usd") or r.get("size_usd"))
    pool = r.get("pool")
    mint_val = r.get("mint")
    arm = r.get("arm")
    name = r.get("name")
    reason = r.get("reason")
    hold_min = _num(r.get("hold_min"))
    pnl_usd = _num(r.get("pnl_usd"))
    pnl_pct = _num(r.get("pnl_pct"))

    # Interval handling.
    tf = str(interval or kwargs.get("interval") or kwargs.get("timeframe") or "minute").lower()
    aliases = {"1m": "minute", "5m": "minute", "15m": "minute", "1h": "hour", "1d": "day",
               "minute": "minute", "hour": "hour", "day": "day"}
    timeframe = aliases.get(tf, "minute")
    aggregate = 1
    if tf in ("5m",):
        aggregate = 5
    elif tf in ("15m",):
        aggregate = 15

    # Determine fetch range to cover the whole trade.
    if limit is None:
        limit = kwargs.get("limit")
    if limit is None:
        if entry_ts is not None and exit_ts is not None:
            dur = max(0.0, exit_ts - entry_ts)
        else:
            dur = 0.0
        if timeframe == "minute":
            bars = int(dur / 60.0) + 120
        elif timeframe == "hour":
            bars = int(dur / 3600.0) + 48
        else:
            bars = int(dur / 86400.0) + 14
        limit = max(60, min(bars, 1000))
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 1000))

    before_ts = before
    if before_ts is None:
        before_ts = kwargs.get("before")
    if before_ts is None and exit_ts is not None:
        before_ts = int(exit_ts) + (60 if timeframe == "minute" else 3600 if timeframe == "hour" else 86400)

    chart = None
    if mint_val or pool:
        try:
            chart = fetch_ohlcv(mint=mint_val or "", pool=pool or "", before=before_ts,
                                limit=limit, timeframe=timeframe, aggregate=aggregate)
        except Exception:
            chart = {"candles": [], "stale": True, "error": "chart unavailable"}
    if not chart or chart.get("error") or not chart.get("candles"):
        # GeckoTerminal unavailable (e.g. 429): candles from the bot own prices, if it recorded them.
        bucket = {"minute": 60, "hour": 3600, "day": 86400}[timeframe] * aggregate
        own = trail_candles(price_trail.load_trail(
            price_trail.trails_file(path(STATE_FILE)), r.get("position_id")), bucket)
        if own:
            chart = {"candles": own, "stale": False, "error": None, "source": "bot"}

    trade = {
        "trade_id": tid,
        "mode": mode,
        "arm": arm,
        "name": name,
        "mint": mint_val,
        "pool": pool,
        "entry_time": entry_ts,
        "exit_time": exit_ts,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "quantity": qty,
        "size_usd": size_usd,
        "realized_pnl": pnl_usd,
        "realized_pnl_pct": pnl_pct,
        "reason": reason,
        "hold_min": hold_min,
    }

    params = r.get("params") or {}
    ref = entry_price
    levels = exit_levels(arm, ref, take_profit=params.get("tp")) if ref else None
    return {
        "available": True,
        "mode": mode,
        "trade_id": tid,
        "trade": trade,
        "identity": {"mint": mint_val, "pool": pool, "arm": arm, "name": name},
        "chart": chart,
        "interval": timeframe,
        "entry_marker": {"price": entry_price, "ts": entry_ts},
        "exit_marker": {"price": exit_price, "ts": exit_ts, "reason": reason},
        "levels": dict(levels, approx=not bool(params.get("ref"))) if levels else None,
        "details": trade,
    }

# Backwards-friendly aliases.

def _strategy_intelligence_payload() -> dict:
    """Read-only snapshot of Strategy Intelligence (Stage C)."""
    if not _HAVE_STRATEGY_INTEL:
        return {"available": False}
    out = {"available": True}
    try:
        view = admin_settings_view()
        out["auto"] = view["PAPER_ADAPTIVE_MODE"]["effective"].strip().lower() in ("1", "true", "yes", "on")
        out["disabled"] = sorted(a.strip() for a in view["PAPER_DISABLED_ARMS"]["effective"].split(",")
                                 if a.strip() and a.strip() != "none")
    except Exception:
        pass
    try:
        if regime_summary is not None:
            out["regime_summary"] = regime_summary()
        if latest_regime_snapshot is not None:
            out["latest_regime"] = latest_regime_snapshot()
    except Exception:
        pass
    try:
        if get_latest_recommendation is not None:
            rec = get_latest_recommendation()
            if rec is not None:
                out["latest_recommendation"] = {
                    "status": rec.get("status"),
                    "regime": rec.get("regime"),
                    "mode": rec.get("mode"),
                    "ranking": rec.get("recommended_ranking") or rec.get("ranking"),
                    "baseline_ranking": rec.get("baseline_ranking"),
                    "rationale": rec.get("rationale"),
                    "allocation": rec.get("allocation"),
                    "input_stats": rec.get("input_stats"),
                    "cooldown_active": rec.get("cooldown_active"),
                    "kill_switch": rec.get("kill_switch"),
                    "timestamp": rec.get("timestamp"),
                }
    except Exception:
        pass
    try:
        if is_kill_switch_active is not None:
            out["kill_switch"] = bool(is_kill_switch_active())
    except Exception:
        pass
    try:
        if list_strategy_manifests is not None:
            manifests = list_strategy_manifests()
            out["manifests"] = [
                {"strategy_id": m.get("strategy_id"), "version": m.get("version"),
                 "status": m.get("status")} for m in manifests
            ]
    except Exception:
        pass
    try:
        if rejections_summary is not None:
            out["rejections"] = rejections_summary()
    except Exception:
        pass
    try:
        if regime_coverage is not None:
            out["regime_coverage"] = regime_coverage()
    except Exception:
        pass
    # Champion model + active configs (E2c/E2b)
    try:
        if get_champion is not None:
            champ = get_champion()
            if champ is not None:
                out["champion_model"] = {
                    "model_id": champ.get("model_id"),
                    "version": champ.get("version"),
                    "family": champ.get("family"),
                    "promoted_at": champ.get("promoted_at"),
                }
    except Exception:
        pass
    try:
        if get_active_config is not None and list_strategy_manifests is not None:
            configs = {}
            for sid in {m.get("strategy_id") for m in (list_strategy_manifests() or [])}:
                cfg = get_active_config(sid)
                if cfg is not None:
                    configs[sid] = cfg.get("params")
            if configs:
                out["active_configs"] = configs
    except Exception:
        pass
    return out


def _manage_watchlist(payload: dict) -> tuple[bool, str, dict]:
    """Manage public watch addresses. No signing or order execution."""
    if not _HAVE_WATCHLIST:
        return False, "wallet list module unavailable", {}
    action = str(payload.get("action") or "import")
    watchlist = CopyWatchlist()
    if action == "discover":
        import wallet_discovery
        raw = payload.get("addresses")
        try:
            addresses = wallet_discovery.parse_addresses(raw if isinstance(raw, str) else "")
        except (ValueError, RecursionError):
            return False, "Invalid address or format. Provide up to 1000 public Solana addresses.", {}
        try:
            accounts = wallet_discovery.inspect_accounts(addresses, config_get("SOLANA_RPC", SETUP.PUBLIC_RPC))
        except ValueError:
            return False, "Could not check the accounts in RPC. Nothing was saved.", {}
        count = watchlist.import_accounts(accounts)
        valid = sum(kind == "wallet" for kind in accounts.values())
        return True, (f"Added {count} new addresses. Recognised wallets: {valid}/{len(accounts)}. "
                      "The remaining new accounts are disabled. Update the list in Helius."), {"imported": count}
    if action == "toggle":
        address = str(payload.get("address", ""))
        row = next((r for r in watchlist.get_entries() if r["address"] == address), None)
        if not row or row["label"] not in ("wallet", LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE):
            return False, "This account is not a recognised wallet.", {}
        ok = watchlist.set_enabled(address, not row["enabled"])
        return ok, "Status changed. Update the list in Helius.", {}
    if action == "sync":
        import helius_webhook
        addresses = watchlist.discovery_addresses()
        if not addresses or payload.get("addresses") != sorted(addresses):
            return False, "The list is empty or changed. Refresh the dashboard.", {}
        ok = helius_webhook.sync_addresses(
            config_get("HELIUS_WEBHOOK_ID"), helius_webhook.api_key(config_get("SOLANA_RPC")),
            config_get("HELIUS_WEBHOOK_SECRET"), addresses)
        if not ok:
            return False, "No sync confirmation. Check the raw webhook, ID, secret and Helius key.", {}
        return True, f"Helius confirmed the list {len(addresses)} addresses.", {}
    if action == "remove":
        address = str(payload.get("address") or "").strip()
        if not address:
            return False, "enter a wallet address", {}
        removed = watchlist.remove(address)
        return removed, "wallet removed" if removed else "the wallet is not on the list", {}

    label = str(payload.get("label") or LABEL_SMART_MONEY)
    if label not in (LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE):
        return False, "invalid wallet label", {}
    raw_addresses = payload.get("addresses", "")
    if not isinstance(raw_addresses, str):
        return False, "addresses must be text", {}
    addresses = list(dict.fromkeys(
        line.strip() for line in raw_addresses.replace(",", "\n").splitlines()
        if line.strip()
    ))
    if not addresses:
        return False, "paste at least one address", {}
    # Solana public keys use base58 and are 32–44 chars. Reject malformed rows
    # as a batch so a typo does not silently create a partial import.
    alphabet = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
    if any(not 32 <= len(address) <= 44 or not set(address) <= alphabet
           for address in addresses):
        return False, "invalid Solana address (base58, 32–44 characters)", {}
    note = str(payload.get("note") or "").strip()[:200] or None
    for address in addresses:
        watchlist.add(address, label=label, enabled=True, note=note)
    return True, f"imported {len(addresses)} wallets to the watch list", {
        "imported": len(addresses),
    }

# --- bot process ----------------------------------------------------------

RESTART_DELAYS = (10, 30, 60, 300)        # seconds; the last one repeats
STABLE_AFTER = 600                        # this much activity resets the gaps

class Bot:
    """The dashboard starts the bot as a separate process - exactly the same as a manual
    `python dex_bot.py`, only with captured output."""

    def __init__(self):
        self.proc = None
        self.logs = deque(maxlen=500)
        self.lock = threading.RLock()      # restart and the supervisor call start/stop under a lock
        self._reset_op = None
        self._desired = None               # a value from this session, more important than the file
        self._reset_backoff()

    def _reset_backoff(self):
        self._attempts, self._retry_at, self._up_since = 0, None, None
        self._notified = False

    def _desired_file(self):
        return os.path.join(os.path.dirname(path(STATE_FILE)), "bot_desired.json")

    def desired(self):
        """Whether the bot should run. A missing or damaged file = no."""
        if self._desired is not None:      # a failed write must not lose "Stop"
            return self._desired
        try:
            with open(self._desired_file(), encoding="utf-8") as fh:
                return json.load(fh)["desired"] is True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def autostart_allowed(self):
        """GUI_AUTOSTART starts only on the first launch or when there was no "Stop"."""
        return self.desired() or not os.path.exists(self._desired_file())

    def set_desired(self, value):
        with self.lock:
            self._reset_backoff()
            self._desired = bool(value)
            target = self._desired_file()
            try:
                with open(target + ".tmp", "w", encoding="utf-8") as fh:
                    json.dump({"desired": bool(value)}, fh)
                os.replace(target + ".tmp", target)
            except OSError as e:
                self.pump(f"GUI: cannot save {target}: {e}")

    def restart(self):
        with self.lock:
            ok, msg = self.stop()
            return self.start() if ok else (ok, msg)

    def supervise(self, now):
        """One supervisor check; True when the bot was started."""
        with self.lock:
            if not self.desired():
                return False
            if self.running():
                self._retry_at = None
                if self._up_since is None:
                    self._up_since = now
                elif now - self._up_since >= STABLE_AFTER:
                    self._attempts, self._notified = 0, False
                return False
            self._up_since = None
            if external_pids():
                self._retry_at = None
                return False
            if self._retry_at is None:
                self._retry_at = now + RESTART_DELAYS[min(self._attempts, len(RESTART_DELAYS) - 1)]
            if now < self._retry_at:
                return False
            self._attempts += 1
            self._retry_at = None
            return self.start(supervised=True)[0]

    def command(self):
        cmd = os.getenv("GUI_BOT_CMD", "").strip()
        return shlex.split(cmd) if cmd else [sys.executable, path("dex_bot.py")]

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def pump(self, line):
        self.logs.append(line)

    def _reader(self, proc):
        for line in proc.stdout:
            self.pump(line.rstrip())
        self.pump(f"GUI: process finished (code {proc.wait()})")

    def start_reset(self, work):
        """Reset in the background (the database copy takes minutes). Until it ends ``start`` refuses."""
        from settings_admin import maintenance
        with self.lock:
            if self.resetting():
                raise RuntimeError("a reset is already in progress")
            if self.running() or external_pids():
                raise RuntimeError("stop the bot before the reset")
            self._reset_op = maintenance.start_op(work, "reset")
            return self._reset_op

    def resetting(self):
        from settings_admin import maintenance
        return (maintenance.status(self._reset_op) or {}).get("status") == "running"

    def start(self, supervised=False):
        with self.lock:
            if self.resetting():
                return False, "a data reset is in progress, wait for it to finish"
            if self.running():
                return False, f"is already running (PID {self.proc.pid})"
            pids = external_pids()
            if pids:
                return False, f"the bot is already running outside the dashboard (PID {pids[0]})"
            cmd = self.command()
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1,
                    env={**os.environ, **({"BOT_SUPERVISED_START": "1"} if supervised else {})})
            except Exception as e:
                return False, f"I cannot start: {e}"
            self.pump("GUI: start " + " ".join(cmd))
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
            return True, f"running (PID {self.proc.pid})"

    def stop(self):
        with self.lock:
            if not self.running():
                return False, "the bot is not running from the dashboard"
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
            return True, "stopped"


BOT = Bot()


def _supervise_loop(stop, interval=5.0):
    while not stop.wait(interval):
        try:
            BOT.supervise(time.monotonic())   # notification "Start" is sent by the bot itself
        except Exception as e:                  # the supervisor must not die
            BOT.pump(f"GUI: bot supervisor error: {type(e).__name__}: {e}")


def external_pids():
    """Bot started from a terminal outside the dashboard - so as not to launch a second
    of a process on the same state files. Linux: /proc, no dependencies."""
    if not os.path.isdir("/proc"):
        return []
    me, out = os.getpid(), []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == me:
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                parts = fh.read().split(b"\0")
        except OSError:
            continue
        if any(os.path.basename(p.decode(errors="ignore")) == "dex_bot.py" for p in parts if p):
            out.append(int(entry))
    return out


def _positive(value, label):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None, f"{label} must be a number"
    if not (v > 0) or v != v or v == float("inf"):
        return None, f"{label} must be greater than zero"
    return f"{v:g}", ""


def save_setup(data):
    """Saves the configuration from the dashboard. Returns (ok, message, extras)."""
    if not isinstance(data, dict):
        return False, "bad data format", {}

    mode = str(data.get("mode") or "quote").strip().lower()
    if mode not in ("quote", "live"):
        return False, "unknown mode", {}
    if mode == "live" and not GUI_AUTH_TOKEN:
        return False, "Secure the dashboard with GUI_AUTH_TOKEN before the LIVE configuration.", {}

    current = SETUP.read_env(ENV_FILE)
    rpc_mode = str(data.get("rpc_mode") or "public")
    warning = ""
    if rpc_mode in ("custom", "preset"):
        rpc = str(data.get("rpc_url") or "").strip() or current.get("SOLANA_RPC", "")
        if not rpc.startswith(("http://", "https://")):
            return False, "The RPC URL must start with http:// or https://", {}
        if rpc != SETUP.PUBLIC_RPC:
            ok, why = SETUP.valid_rpc(rpc)
            if not ok:
                warning = f"RPC did not respond ({why}) - saved anyway"
    else:
        rpc = SETUP.PUBLIC_RPC

    values = {
        "LIVE_MODE": mode,
        "LIVE_CONFIRM": "YES" if mode == "live" else "",
        "SOLANA_RPC": rpc,
    }

    if mode == "live":
        trade, err = _positive(data.get("trade_sol") or current.get("TRADE_SOL") or "0.05", "TRADE_SOL")
        if err:
            return False, err, {}
        values["TRADE_SOL"] = trade
    else:
        trade, err = _positive(data.get("trade_usd") or current.get("TRADE_USD") or "10", "TRADE_USD")
        if err:
            return False, err, {}
        demo, err = _positive(data.get("demo_start") or current.get("DEMO_START_USD") or "1000",
                              "demo balance")
        if err:
            return False, err, {}
        values["TRADE_USD"] = trade
        values["DEMO_START_USD"] = demo

    wallet_pub = ""
    if mode == "live":
        if str(data.get("confirm") or "").strip().upper() != "YES":
            return False, "live mode: type YES in the confirmation field", {}
        kind = str(data.get("wallet_kind") or "file")
        value = str(data.get("wallet") or "").strip()
        if value:
            try:
                wallet_pub, _ = SETUP.wallet_pubkey(kind, value)
            except ValueError as e:
                return False, str(e), {}
            if kind == "file":
                values["SOLANA_KEYPAIR_PATH"] = os.path.expanduser(value)
                values["WALLET_PRIVATE_KEY"] = ""
            else:
                values["WALLET_PRIVATE_KEY"] = value
                values["SOLANA_KEYPAIR_PATH"] = ""
        elif not (current.get("SOLANA_KEYPAIR_PATH") or current.get("WALLET_PRIVATE_KEY")):
            return False, "live mode requires a wallet (a JSON file or a base58 key)", {}

    jupiter = str(data.get("jupiter") or "").strip()
    if jupiter:
        values["JUPITER_API_KEY"] = jupiter
    values["X_VERIFY_REQUIRED"] = (
        "true" if data.get("x_verify_required") else "false"
    )
    x_bearer = str(data.get("x_bearer_token") or "").strip()
    if x_bearer:
        values["X_BEARER_TOKEN"] = x_bearer

    # --- Data source API keys (optional) ---
    ds_key = str(data.get("dexscreener_api_key") or "").strip()
    if ds_key:
        values["DEXSCREENER_API_KEY"] = ds_key
    rc_key = str(data.get("rugcheck_api_key") or "").strip()
    if rc_key:
        values["RUGCHECK_API_KEY"] = rc_key

    gmgn_key = data.get("gmgn_api_key") or ""
    if not isinstance(gmgn_key, str) or (gmgn_key and not gmgn.valid_key(gmgn_key)):
        return False, "Invalid GMGN API key.", {}
    if data.get("gmgn_public") is True and gmgn_key:
        return False, "Choose the demo or your own GMGN key.", {}
    if gmgn_key or data.get("gmgn_public") is True:
        values["GMGN_API_KEY"] = gmgn_key
    if isinstance(data.get("gmgn_enabled"), bool):
        values["GMGN_ENABLED"] = "true" if data["gmgn_enabled"] else "false"

    # --- AI advisor ---
    ai_mode = str(data.get("ai_mode") or "off").strip().lower()
    if ai_mode not in ("off", "shadow", "veto", "helper"):
        ai_mode = "off"
    values["AI_MODE"] = ai_mode

    ai_url = str(data.get("ai_url") or "").strip()
    if ai_url:
        values["AI_ADVISOR_URL"] = ai_url

    ai_key = str(data.get("ai_key") or "").strip()
    if ai_key:
        values["AI_ADVISOR_KEY"] = ai_key

    ai_model = str(data.get("ai_model") or "").strip()
    if ai_model:
        values["AI_ADVISOR_MODEL"] = ai_model

    raw = data.get("max_position")
    if raw not in (None, ""):
        try:
            v = float(raw)
        except (TypeError, ValueError):
            return False, "max position must be a number", {}
        if v < 0 or v != v or v == float("inf"):
            return False, "max position must not be negative", {}
        values["MAX_POSITION_USD"] = f"{v:g}"

    for field, env_key, label in (
        ("min_age", "MIN_AGE_MIN", "min. token age"),
        ("min_liq", "MIN_LIQ", "min. liquidity"),
        ("scan_sec", "SCAN_SEC", "scan every"),
        ("risk_mult", "MAX_RISK_MULT", "max risk multiplier"),
    ):
        raw = data.get(field)
        if raw not in (None, ""):
            value, err = _positive(raw, label)
            if err:
                return False, err, {}
            values[env_key] = value

    try:
        SETUP.write_env(values)
    except SystemExit as e:
        return False, str(e), {}
    for key in settings_admin.SCHEMA:   # a single truth: .env and the settings store agree
        if key not in values:
            continue
        try:
            settings_admin.update({key: values[key]}, "setup")
        except Exception as e:       # invalid for the store: let the new .env win
            print(f"settings: {key} outside the store range, clearing the override ({e})", flush=True)
            try:
                settings_admin.clear(key, "setup")
            except Exception:
                pass

    # Immediately for the dashboard and for a bot process started after this change.
    for key, value in values.items():
        if value == "":
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    msg = ".env saved"
    if mode == "live" and wallet_pub:
        msg += f" · wallet {wallet_pub}"
    if warning:
        msg += " · " + warning

    restarted = False
    if BOT.running():
        restarted, bot_msg = BOT.restart()
        msg += " · bot: " + bot_msg
    elif external_pids():
        msg += " · the bot runs outside the dashboard, restart it manually"
    elif BOT.desired():
        msg += " · the bot is not running, the dashboard will start it itself"
    else:
        msg += " · bot stopped, click Start"

    return True, msg, {"restarted": restarted, "warning": warning, "wallet": wallet_pub}

# --- HTTP ----------------------------------------------------------------

_ERROR_PAGE = """<!doctype html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Error __CODE__</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0e1116;color:#d7dce2;
font:16px system-ui,sans-serif}main{text-align:center;padding:24px;max-width:480px}
h1{font-size:72px;margin:0;color:#e5534b}p{color:#9aa4b0}a{color:#58a6ff}</style></head>
<body><main><h1>__CODE__</h1><p>__MSG__</p><a href="/">Back to the dashboard</a></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "cryptobot-gui"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass                                  # polling every 3 s does not litter the terminal

    def _send(self, body, ctype, code=200, cache="no-store"):
        data = body.encode("utf-8")
        gz = len(data) > 1024 and "gzip" in self.headers.get("Accept-Encoding", "")
        if gz:                                      # JSON and HTML shrink ~10x: key on the phone
            data = gzip.compress(data, 5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if code == 401 and GUI_AUTH_TOKEN:
            self.send_header("WWW-Authenticate", 'Basic realm="Cryptobot", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(data)

    # Error page for stdlib (send_error: bad request syntax, 414, 501...).
    error_message_format = _ERROR_PAGE.replace("%", "%%").replace("__CODE__", "%(code)d").replace(
        "__MSG__", "%(message)s")
    error_content_type = "text/html;charset=utf-8"

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            raise                                   # the client disconnected: there is nobody to answer
        except Exception:
            import traceback
            traceback.print_exc()
            self.close_connection = True
            try:                                    # shortcut: after a partially sent response a 500 will not work, the log remains
                self._json({"ok": False, "msg": "server error, details in the dashboard log"}, 500)
            except OSError:
                pass

    def _json(self, obj, code=200):
        # A browser typed into the address bar (Accept: text/html) gets a page; dashboard fetch (Accept: */*) still JSON.
        if code >= 400 and "text/html" in self.headers.get("Accept", ""):
            msg = html.escape(str(obj.get("msg", "")) if isinstance(obj, dict) else "")
            page = _ERROR_PAGE.replace("__CODE__", str(code)).replace("__MSG__", msg)
            self._send(page, "text/html; charset=utf-8", code)
            return
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code)

    def _auth_ok(self, *, write=False):
        if GUI_AUTH_TOKEN:
            scheme, _, credential = self.headers.get("Authorization", "").strip().partition(" ")
            if scheme.lower() == "basic":
                expected = base64.b64encode(f"cryptobot:{GUI_AUTH_TOKEN}".encode())
                return hmac.compare_digest(credential.encode(), expected)
            return scheme.lower() == "bearer" and any(
                hmac.compare_digest(credential.encode(), token.encode())
                for token in (GUI_AUTH_TOKEN, SESSION_TOKEN)
            )
        # TEMPORARILY without a token: writes from the LAN/Tailscale (to restore: localhost only).
        # The Host header protects against DNS rebinding, the socket address cuts off the internet.
        authority = (self.headers.get("Host") or "").strip().lower()
        match = re.fullmatch(r"(\[[^\]]+\]|[^\[\]:]+)(?::[0-9]+)?", authority)
        if not match:
            return not write and not authority
        host = match[1]
        if not write:
            return True   # read: without a Host check (write still only locally or with a token)
        proxy_headers = {"forwarded", "via", "x-real-ip", "cf-connecting-ip", "tailscale-user-login"}
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:   # name: only one that a foreign site will not redirect to our address
            if "." in host and not host.endswith((".local", ".lan", ".home.arpa", ".ts.net")):
                return False
        peer = ipaddress.ip_address(self.client_address[0])
        return ((peer.is_private or peer in _TAILSCALE_NET)
                and not any(name.lower() in proxy_headers or name.lower().startswith("x-forwarded-")
                            for name in self.headers))

    def _deny(self, *, write=False):
        if GUI_AUTH_TOKEN:
            self._json({"ok": False, "msg": "no authorisation"}, 401)
        elif write:
            self._json({"ok": False, "msg": "a write from outside the local network requires GUI_AUTH_TOKEN"}, 403)
        else:
            self._json({"ok": False, "msg": "no access"}, 403)

    def _admin_ok(self):
        """An extension point for roles after the dashboard access check."""
        ok = True
        if not ok:
            self._json({"ok": False, "msg": "no permissions"}, 403)
        return ok

    def _read_small(self, limit=4096):
        """The request body for ``limit`` bytes; greater = ValueError (we do not leave the rest in the socket)."""
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= limit:
            self.close_connection = True
            raise ValueError("request too large")
        return self.rfile.read(n)

    def do_GET(self):
        if not self._auth_ok():
            self._deny()
            return
        route = self.path.split("?")[0]
        if route in ("/", "/index.html"):
            # The page shell only, without data: it opens at once, data is pulled by /api/state.
            page = (HTML.replace("__REFRESH__", str(REFRESH_MS))
                        .replace("__INITIAL_DATA__", "null"))
            self._send(page, "text/html; charset=utf-8")
        elif route in VENDOR_FILES:
            body = vendor_asset(route)
            if body is None:
                self._json({"ok": False, "msg": "no chart library file"}, 404)
            else:
                self._send(body, "text/javascript; charset=utf-8", cache="private, max-age=86400")
        elif route == "/api/strategy-lab":
            try:
                with open("/app/data/strategy-lab.json", encoding="utf-8") as lab_file:
                    body = lab_file.read()
                self._send(body, "application/json; charset=utf-8")
            except FileNotFoundError:
                self._json({"ok": False}, 503)
        elif route == "/api/micro-ai":
            self._json(micro_ai.payload(parse_qs(urlparse(self.path).query)))
        elif route == "/api/ohlcv":
            qs = parse_qs(urlparse(self.path).query)
            mint = (qs.get("mint") or [""])[0]
            pool = (qs.get("pool") or [""])[0]
            before_raw = (qs.get("before_timestamp") or qs.get("before") or [None])[0]
            before = None
            if before_raw not in (None, ""):
                try:
                    before = int(float(before_raw))
                except (TypeError, ValueError):
                    before = None
            limit_raw = (qs.get("limit") or [None])[0]
            try:
                limit = int(limit_raw) if limit_raw not in (None, "") else 100
            except (TypeError, ValueError):
                limit = 100
            timeframe = (qs.get("interval") or qs.get("timeframe") or ["minute"])[0]
            agg_raw = (qs.get("aggregate") or ["1"])[0]
            try:
                aggregate = int(agg_raw)
            except (TypeError, ValueError):
                aggregate = 1
            self._json(fetch_ohlcv(mint=mint, pool=pool, before=before, limit=limit,
                                   timeframe=timeframe, aggregate=aggregate))
        elif route == "/api/scanner":
            qs = parse_qs(urlparse(self.path).query)
            if "mints" in qs:
                try:
                    self._json(scan_events.latest_scan_events(qs["mints"][0].split(",")[:100]))
                except Exception:
                    self._json({"ok": False, "msg": "scanner data unavailable"}, 503)
                return
            limit_raw = (qs.get("limit") or ["50"])[0]
            try:
                limit = int(limit_raw)
            except (TypeError, ValueError):
                self._json({"ok": False, "msg": "invalid limit"}, 400)
                return
            if limit < 1 or limit > 200:
                limit = max(1, min(limit, 200))
            stage = (qs.get("stage") or ["all"])[0]
            if stage not in ("all", "discovered", "evaluated", "rejected", "shortlisted", "entered"):
                self._json({"ok": False, "msg": "invalid stage"}, 400)
                return
            q = (qs.get("q") or [""])[0]
            if len(q) > 200:
                q = q[:200]
            before_raw = (qs.get("before") or [None])[0]
            before = None
            if before_raw not in (None, ""):
                try:
                    before = float(before_raw)
                except (TypeError, ValueError):
                    self._json({"ok": False, "msg": "invalid before"}, 400)
                    return
            if not _HAVE_SCAN_EVENTS or query_scan_events is None:
                self._json([])
                return
            try:
                events = query_scan_events(limit=limit, stage=stage, q=q, before=before)
            except Exception:
                self._json([])
                return
            self._json(events)
        elif route == "/api/copy_trading":
            self._json(_copy_trading_payload())
        elif route == "/api/fx":
            self._json(_fx_payload())
        elif route == "/api/shadow":
            self._json(_shadow_payload())
        elif route == "/api/shadow-wallet":
            try:
                report = shadow_wallet.report(shadow_wallet.database(path(STATE_FILE)))
                self._json({"ok": True, **report})
            except Exception:
                self._json({"ok": False, "msg": "Wallet unavailable. Check the bot process, quote mode and SHADOW_ENABLED."}, 503)
        elif route == "/api/state":
            copy = "copy" in parse_qs(urlparse(self.path).query)
            self._send(state_json(copy), "application/json; charset=utf-8")
        elif route == "/api/wallets":
            self._json(_wallets_list_payload())
        elif route.startswith("/api/wallets/"):
            addr = route[len("/api/wallets/"):]
            addr = unquote(addr).strip()
            if not _valid_solana_address(addr):
                self._json({"ok": False, "msg": "invalid Solana address (base58, 32–44 characters)"}, 400)
                return
            self._json(_wallet_detail_payload(addr))
        elif route in ("/api/token",) or route.startswith("/api/token/"):
            qs = parse_qs(urlparse(self.path).query)
            mint = None
            pool = (qs.get("pool") or [None])[0]
            if route.startswith("/api/token/"):
                mint = unquote(route[len("/api/token/"):]).strip()
            if not mint:
                mint = (qs.get("mint") or qs.get("address") or qs.get("token") or [""])[0]
            self._json(_token_detail_payload(mint=mint, pool=pool))
        elif route in ("/api/position", "/api/positions") or route.startswith("/api/position/") or route.startswith("/api/positions/"):
            qs = parse_qs(urlparse(self.path).query)
            pid = None
            if route.startswith("/api/position/") or route.startswith("/api/positions/"):
                pid = unquote(route.split("/", 3)[-1]).strip()
            if not pid:
                pid = (qs.get("id") or qs.get("position_id") or qs.get("position") or [""])[0]
            pool = (qs.get("pool") or [None])[0]
            arm = (qs.get("arm") or [None])[0]
            self._json(_position_detail_payload(position_id=pid, pool=pool, arm=arm))
        elif route == "/api/stats":
            qs = parse_qs(urlparse(self.path).query)
            self._json(_stats_payload((qs.get("mode") or ["paper"])[0].lower(), (qs.get("day") or [None])[0]))
        elif route in ("/api/trades", "/api/trade-history", "/api/trade_history"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            try:
                limit = int(qs.get("limit", ["100"])[0])
                offset = int(qs.get("offset", ["0"])[0])
                if limit < 1 or offset < 0:
                    raise ValueError
            except ValueError:
                self._json({"ok": False, "msg": "invalid limit or offset"}, 400)
                return
            qs = {key: [value for value in values if value] for key, values in qs.items()}
            filters = {
                "limit": limit,
                "offset": offset,
                "date_from": (qs.get("date_from") or qs.get("from") or [None])[0],
                "date_to": (qs.get("date_to") or qs.get("to") or [None])[0],
                "token": (qs.get("token") or qs.get("mint") or [None])[0],
                "strategy": (qs.get("strategy") or qs.get("arm") or [None])[0],
                "outcome": (qs.get("outcome") or [None])[0],
                "mode": (qs.get("mode") or ["paper"])[0],
            }
            self._json(_trade_history_payload(filters))
        elif route in ("/api/trade-chart", "/api/trade_chart", "/api/trades/chart",
                      "/api/trade-history/chart", "/api/trade_history/chart"):
            qs = parse_qs(urlparse(self.path).query)
            trade_id = (qs.get("trade_id") or qs.get("id") or qs.get("trade") or [None])[0]
            mode = (qs.get("mode") or ["paper"])[0]
            interval = (qs.get("interval") or qs.get("timeframe") or [None])[0]
            limit_raw = (qs.get("limit") or [None])[0]
            try:
                limit = int(limit_raw) if limit_raw not in (None, "") else None
            except (TypeError, ValueError):
                limit = None
            mint = (qs.get("mint") or qs.get("token") or [None])[0]
            ts = (qs.get("ts") or qs.get("exit_ts") or qs.get("exit_time") or [None])[0]
            before_raw = (qs.get("before_timestamp") or qs.get("before") or [None])[0]
            before = None
            if before_raw not in (None, ""):
                try:
                    before = int(float(before_raw))
                except (TypeError, ValueError):
                    before = None
            self._json(_trade_chart_payload(trade_id=trade_id, mode=mode, interval=interval,
                                            limit=limit, before=before, mint=mint, ts=ts))
        elif route.startswith("/api/trades/") and route.endswith("/chart"):
            qs = parse_qs(urlparse(self.path).query)
            part = route[len("/api/trades/"):-len("/chart")].strip("/")
            part = unquote(part).strip()
            mode = (qs.get("mode") or ["paper"])[0]
            interval = (qs.get("interval") or qs.get("timeframe") or [None])[0]
            self._json(_trade_chart_payload(trade_id=part or None, mode=mode, interval=interval,
                                            mint=(qs.get("mint") or [None])[0],
                                            ts=(qs.get("ts") or [None])[0]))
        elif route.startswith("/api/trade-history/") and route.endswith("/chart"):
            qs = parse_qs(urlparse(self.path).query)
            part = route[len("/api/trade-history/"):-len("/chart")].strip("/")
            part = unquote(part).strip()
            self._json(_trade_chart_payload(trade_id=part or None, mode=(qs.get("mode") or ["paper"])[0],
                                            interval=(qs.get("interval") or [None])[0]))
        elif route.startswith("/api/trade_history/") and route.endswith("/chart"):
            qs = parse_qs(urlparse(self.path).query)
            part = route[len("/api/trade_history/"):-len("/chart")].strip("/")
            part = unquote(part).strip()
            self._json(_trade_chart_payload(trade_id=part or None, mode=(qs.get("mode") or ["paper"])[0],
                                            interval=(qs.get("interval") or [None])[0]))
        elif route == "/api/admin/settings":
            if self._admin_ok():
                self._json({"ok": True, "settings": admin_settings_view()})
        elif route in ("/api/admin/memory", "/api/admin/memory/export"):
            if self._admin_ok():
                import memory as mem
                try:
                    if route.endswith("/export"):
                        self._json({"ok": True, "data": mem.export_data()})
                    else:
                        d = mem.export_data()
                        self._json({"ok": True, "enabled": mem.enabled(),
                                    "lessons": len(d["lessons"]), "events": len(d["events"])})
                except Exception as e:
                    self._json({"ok": False, "msg": str(e)[:300]}, 503)
        elif route == "/api/admin/backups":
            if self._admin_ok():
                from settings_admin import maintenance
                qs = parse_qs(urlparse(self.path).query)
                op = (qs.get("op") or [None])[0]
                plan = (qs.get("restore_plan") or [None])[0]
                dry = (qs.get("import_dry_run") or [None])[0]
                if dry:
                    self._json({"ok": True, "import": maintenance.import_dry_run(dry)})
                elif plan:
                    self._json({"ok": True, "plan": maintenance.restore_plan(plan)})
                else:
                    self._json({"ok": True, "backups": maintenance.list_backups(),
                                "op": maintenance.status(op) if op else None})
        elif route == "/api/admin/notifications":
            if self._admin_ok():
                from settings_admin import notify
                self._json({"ok": True, "history": notify.history(), "status": notify.status()})
        elif route == "/api/admin/settings/history":
            if self._admin_ok():
                self._json({"ok": True, "history": settings_admin.history()})
        else:
            self._json({"ok": False, "msg": "there is no such address"}, 404)

    def do_POST(self):
        if not self._auth_ok(write=True):
            self.close_connection = True
            self._deny(write=True)
            return
        # Custom header = a simple CSRF guard: a foreign site will not send it without a preflight,
        # and we do not answer OPTIONS/CORS.
        if self.headers.get("X-GUI") != "1":
            self._json({"ok": False, "msg": "missing X-GUI header"}, 403)
            return
        _STATE_CACHE.clear()                       # after an action (deposit, start, save) show the fresh state
        if self.path == "/api/micro-ai/collector":
            if not GUI_AUTH_TOKEN:
                self._json({"ok": False, "msg": "Dashboard authentication required"}, 403)
                return
            try:
                action = json.loads(self._read_small()).get("action")
            except (ValueError, AttributeError):
                action = None
            if action not in ("start", "stop", "auto", "gmgn", "hybrid", "gecko"):
                self._json({"ok": False, "msg": "Unknown action"}, 400)
                return
            self._json(micro_ai.control(action))
            return
        if self.path == "/api/live-buys/stop":
            if not GUI_AUTH_TOKEN:
                self._json({"ok": False, "msg": "Dashboard authentication required"}, 403)
                return
            try:
                live_gate.stop_file().touch(mode=0o600)
            except OSError:
                self._json({"ok": False, "msg": "Could not stop the buys"}, 503)
            else:
                self._json({"ok": True})
            return
        if self.path == "/api/shadow-wallet":
            try:
                shadow_wallet.configure(shadow_wallet.database(path(STATE_FILE)),
                                        json.loads(self._read_small()))
            except ValueError as exc:
                self._json({"ok": False, "msg": str(exc)[:160]}, 400)
            except Exception:
                self._json({"ok": False, "msg": "Could not save the simulation settings"}, 503)
            else:
                self._json({"ok": True})
            return
        if self.path in ("/api/admin/reset/ml-events", "/api/admin/reset/ml-evaluations",
                         "/api/admin/reset/ml-adaptive"):
            if not self._admin_ok():
                return
            try:
                payload = json.loads(self._read_small() or b"{}")
                from settings_admin import maintenance
                scope = {"ml-events": "events", "ml-evaluations": "evaluations",
                         "ml-adaptive": "adaptive"}[self.path.rsplit("/", 1)[1]]
                confirm = str(payload.get("confirm") or "")
                if payload.get("apply"):
                    out = {"op": BOT.start_reset(lambda: maintenance.reset_ml_events(
                        apply=True, confirm=confirm, scope=scope))}
                else:
                    out = maintenance.reset_ml_events(scope=scope)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)[:300]}, 400)
                return
            self._json({"ok": True, **out})
            return
        if self.path == "/api/admin/reset/paper":
            if not self._admin_ok():
                return
            try:
                payload = json.loads(self._read_small() or b"{}")
                from settings_admin import maintenance
                confirm = str(payload.get("confirm") or "")
                if payload.get("apply"):
                    out = {"op": BOT.start_reset(lambda: maintenance.reset_paper(
                        apply=True, confirm=confirm))}
                else:
                    out = maintenance.reset_paper()
            except Exception as e:                      # including a refused ledger write lock
                self._json({"ok": False, "msg": str(e)[:300]}, 400)
                return
            self._json({"ok": True, **out})
            return
        if self.path == "/api/admin/reset/config":
            if not self._admin_ok():
                return
            try:
                payload = json.loads(self._read_small() or b"{}")
                out = settings_admin.reset_config(apply=bool(payload.get("apply")),
                                                  confirm=str(payload.get("confirm") or ""))
            except Exception as e:
                self._json({"ok": False, "msg": str(e)[:300]}, 400)
                return
            self._json({"ok": True, **out})
            return
        if self.path in ("/api/admin/memory/toggle", "/api/admin/memory/import", "/api/admin/memory/clear"):
            if not self._admin_ok():
                return
            try:
                import memory as mem
                payload = json.loads(self._read_small(16 * 1024 * 1024) or b"{}")
                action = self.path.rsplit("/", 1)[1]
                if action == "toggle":
                    out = {"enabled": mem.set_enabled(bool(payload.get("enabled")))}
                elif action == "import":
                    out = mem.import_data(payload.get("data"), replace=bool(payload.get("replace")))
                else:
                    if payload.get("confirm") != "CLEAR MEMORY":
                        raise PermissionError("type the confirmation: CLEAR MEMORY")
                    out = mem.clear()
            except Exception as e:
                self._json({"ok": False, "msg": str(e)[:300]}, 400)
                return
            self._json({"ok": True, **out})
            return
        if self.path == "/api/admin/backups":
            if self._admin_ok():
                from settings_admin import maintenance
                self._json({"ok": True, "op": maintenance.start()})
            return
        if self.path == "/api/admin/notifications/test":
            if self._admin_ok():
                from settings_admin import notify
                self._json({"ok": True, "result": notify.send_test()})
            return
        if self.path == "/api/admin/settings":
            if not self._admin_ok():
                return
            try:
                payload = json.loads(self._read_small() or b"{}")
                if not isinstance(payload, dict):
                    payload = {}
                if "clear" in payload:          # "Restore": remove the override, .env/defaults apply again
                    restart = admin_settings_clear(payload.get("clear"))
                else:
                    restart = settings_admin.update(payload.get("changes"), "owner")
            except (ValueError, UnicodeDecodeError) as e:   # including SettingsError
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            self._json({"ok": True, "restart_required": restart})
            return
        if self.path == "/api/stage/promote":
            self._json(_promote_stage())
            return
        if self.path == "/api/start":
            with BOT.lock:
                BOT.set_desired(True)
                ok, msg = BOT.start()
        elif self.path == "/api/stop":
            with BOT.lock:
                BOT.set_desired(False)
                ok, msg = BOT.stop()
        elif self.path == "/api/setup":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "bad data size"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._json({"ok": False, "msg": "bad JSON"}, 400)
                return
            ok, msg, extra = save_setup(payload)
            self._json({"ok": ok, "msg": msg, **extra}, 200 if ok else 400)
            return
        elif self.path == "/api/deposit":
            try:
                payload = json.loads(self._read_small() or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "bad JSON"}, 400)
                return
            ok, msg = paper_wallet.add_deposit(
                paper_wallet.wallet_file(path(STATE_FILE)),
                payload.get("usd") if isinstance(payload, dict) else None, "panel")
            self._json({"ok": ok, "msg": msg}, 200 if ok else 400)
            return
        elif self.path == "/api/watchlist":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "bad data size"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "bad JSON"}, 400)
                return
            if not isinstance(payload, dict):
                self._json({"ok": False, "msg": "expected a JSON object"}, 400)
                return
            if payload.get("action") == "sync" and not self._admin_ok():
                return
            ok, msg, extra = _manage_watchlist(payload)
            self._json({"ok": ok, "msg": msg, **extra}, 200 if ok else 400)
            return
        elif self.path == "/api/copy_controls":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "bad data size"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "bad JSON"}, 400)
                return
            action = str(payload.get("action") or "").strip().lower()
            # Live may never be enabled through the GUI/API.
            if "live" in action:
                self._json({"ok": False, "msg": "LIVE cannot be enabled from GUI/API"}, 400)
                return
            try:
                from ml.ml_base.copy_trading import (
                    set_copy_module_status, set_copy_wallet_status)
                if action == "pause_module":
                    result = set_copy_module_status("PAUSED", reason=str(payload.get("reason") or ""))
                elif action == "resume_module":
                    result = set_copy_module_status("ACTIVE", reason=str(payload.get("reason") or ""))
                elif action == "emergency_stop":
                    result = set_copy_module_status("EMERGENCY", reason=str(payload.get("reason") or ""))
                elif action == "reset_emergency":
                    result = set_copy_module_status("PAUSED", reason="reset from the dashboard", reset_emergency=True)
                elif action in ("pause_wallet", "resume_wallet"):
                    result = set_copy_wallet_status(
                        str(payload.get("address") or "").strip(),
                        "PAUSED" if action == "pause_wallet" else "ACTIVE")
                else:
                    self._json({"ok": False, "msg": "unknown copy action"}, 400)
                    return
            except Exception as e:
                self._json({"ok": False, "msg": f"copy check error: {e}"}, 400)
                return
            self._json({"ok": True, "result": result})
            return
        elif self.path == "/api/ai_ask":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "bad data size"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._json({"ok": False, "msg": "bad JSON"}, 400)
                return
            if not isinstance(payload, dict):
                self._json({"ok": False, "msg": "expected a JSON object"}, 400)
                return
            question = str(payload.get("question") or "").strip()
            system = str(payload.get("system") or "").strip() or None
            if not question:
                self._json({"ok": False, "msg": "no question"}, 400)
                return
            try:
                import ai_advisor
                answer = ai_advisor.ask(question, system=system)
            except Exception as e:
                self._json({"ok": False, "msg": f"AI error: {e}"}, 500)
                return
            self._json({"ok": bool(answer), "answer": answer or "", "msg": "no response from the AI" if not answer else ""})
            return
        else:
            ok, msg = False, "there is no such action"
        self._json({"ok": ok, "msg": msg}, 200 if ok else 409)

# --- page ---------------------------------------------------------------

HTML = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), encoding="utf-8").read()
# The chart library is kept in the repo (no CDN): the browser talks to nobody except the dashboard.
VENDOR_FILES = {"/vendor/lightweight-charts.js": "lightweight-charts.standalone.production.js"}
_VENDOR_CACHE = {}


def vendor_asset(route):
    """Content of a file from gui/vendor for a known path or None (only the VENDOR list_FILES, no path traversal)."""
    name = VENDOR_FILES.get(route)
    if not name:
        return None
    if name not in _VENDOR_CACHE:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", name),
                      encoding="utf-8") as fh:
                _VENDOR_CACHE[name] = fh.read()
        except OSError:
            return None
    return _VENDOR_CACHE[name]


def exposure_warning(host, token):
    """Warns about open write access when the dashboard listens on a network address."""
    local = ("127.0.0.1", "localhost", "::1")
    if token or host in local:
        return None
    return (f"The dashboard listens on {host} without GUI_AUTH_TOKEN. Anyone on the LAN/Tailscale "
            "can control the bot. Set GUI_AUTH_TOKEN to lock this.")


def main():
    warning = exposure_warning(HOST, GUI_AUTH_TOKEN)
    if warning:
        print(warning, flush=True)
    try:
        srv = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        raise SystemExit(f"I cannot open http://{HOST}:{PORT}: {e}\n"
                         f"Set GUI_PORT to another port, e.g. GUI_PORT=8767 python gui.py")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"Panel: http://{HOST}:{PORT}  (Ctrl+C ends the dashboard and the bot from the dashboard)")
    stop_supervisor = threading.Event()
    supervisor = threading.Thread(target=_supervise_loop, args=(stop_supervisor,),
                                  name="bot-supervisor", daemon=True)
    try:
        if os.getenv("GUI_AUTOSTART", "").strip() == "1" and BOT.autostart_allowed():
            BOT.set_desired(True)
            ok, message = BOT.start()
            if not ok:
                raise SystemExit(f"I cannot start the bot: {message}")
        supervisor.start()
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_supervisor.set()               # the supervisor must not resume a bot that is shutting down
        if supervisor.is_alive():
            supervisor.join(timeout=15)
        srv.server_close()
        if BOT.running():
            print("Stopping the bot started from the dashboard...")
            BOT.stop()


if __name__ == "__main__":
    main()
