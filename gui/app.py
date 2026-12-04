"""
Lekki panel WWW do bota - tylko biblioteka standardowa, zero nowych zależności.

Uruchom:  python gui/app.py   ->  http://127.0.0.1:8765

Panel niczego nie liczy po swojemu: czyta pliki, które bot już zapisuje
(dex_state.json, dex_trades.csv, dex_live_trades.csv, dex_memory.json)
i pokazuje pozycje, wyniki, pamięć oraz logi. Może też wystartować i
zatrzymać bota jako proces potomny (przycisk Start/Stop).

Świadomie NIE ma tu bazy, frameworka ani API do handlu: bot pozostaje
jedynym miejscem, które otwiera pozycje. Panel jest tylko oknem.
"""


# Spis treści (sekcje):
# 1. Konfiguracja i ścieżki plików
# 2. Wczytywanie danych (stan, transakcje, pamięć, logi)
# 3. Obsługa procesu bota (Start/Stop)
# 4. Serwer HTTP i endpointy
# 5. Renderowanie widoków (HTML)
import os
import sys
import csv
import gzip
import hmac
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

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog repo, nie gui/
if ROOT not in sys.path:                 # żeby `import dex_bot` działał przy `python gui/app.py`
    sys.path.insert(0, ROOT)
import fx
import live_stage
import settings_admin
import paper_wallet
import price_trail
import shadow
ENV_FILE = os.path.join(ROOT, ".env")

try:
    import paper_trades
except Exception:  # pragma: no cover - moduł jest w repo; brak = pusta historia PAPER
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
    """Wspólny zapis .env z kreatorem CLI - bez kopiowania logiki."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("cryptobot_setup", os.path.join(ROOT, "tools", "setup.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

SETUP = _load_setup_module()
HOST = os.getenv("GUI_HOST", "127.0.0.1")
PORT = int(os.getenv("GUI_PORT", "8765"))
GUI_AUTH_TOKEN = os.getenv("GUI_AUTH_TOKEN", "").strip()
# Generowany przy każdym starcie panelu, nigdzie nie wypisywany; na razie nie jest wymagany (każdy jest administratorem do czasu
# wprowadzenia użytkowników). Z tokenem w nagłówku Authorization: Bearer działają skrypty, gdy włączymy wymóg.
SESSION_TOKEN = secrets.token_urlsafe(32)
_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]"} | {
    h.strip().lower() for h in os.getenv("GUI_ALLOWED_HOSTS", "").split(",") if h.strip()}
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
        _OHLCV_POOL_BY_MINT[mint] = {"ts": time.time(), "pool": pool}
    return pool, None


def fetch_ohlcv(mint="", pool="", before=None, before_timestamp=None, limit=100, timeframe="minute", aggregate=1):
    """Read-only GeckoTerminal candles for a pool.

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

    if not pool:
        pool, err = _resolve_pool_from_mint(mint)
        if not pool:
            return {"candles": [], "stale": False, "error": err or "pool not found"}

    if before is None:
        before = before_timestamp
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
        _OHLCV_CACHE[cache_key] = {"ts": time.time(), "candles": parsed}
        if before is None and (timeframe, aggregate, limit) == ("minute", 1, 100):
            _OHLCV_CACHE[pool] = {"ts": time.time(), "candles": parsed}
    return {"candles": parsed, "stale": False, "error": None}

def get_ohlcv(*args, **kwargs):
    return fetch_ohlcv(*args, **kwargs)


ohlcv = fetch_ohlcv

# Backwards-friendly aliases used by tests / future UI code.
fetch_position_ohlcv = fetch_ohlcv

STATE_FILE = os.getenv("DEX_STATE_FILE", "dex_state.json")
# Historia PAPER jest w ledgerze (baza), nie w CSV; LIVE nadal w CSV.
LIVE_TRADES_FILE = os.getenv("DEX_LIVE_TRADES_FILE", "dex_live_trades.csv")
MEMORY_FILE = os.getenv("DEX_MEMORY_STATE", "dex_memory.json")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS", "").strip()

# Opcjonalne dane łańcuchowe (Stage 9/10) - tylko do odczytu, nigdy nie
# wykonują transakcji. Import chroniony: panel działa też bez pakietu ml.
try:  # pragma: no cover - zależne od ml/
    from ml.ml_base.onchain import onchain_summary, latest_onchain_snapshot
    from ml.ml_base.wallet import (wallet_summary, latest_wallet_snapshot,
                                   latest_wallet_baseline, wallet_baseline_age,
                                   is_baseline_fresh)
    _HAVE_ONCHAIN = True
except Exception:  # pragma: no cover - ml niedostępne
    onchain_summary = latest_onchain_snapshot = None
    wallet_summary = latest_wallet_snapshot = None
    latest_wallet_baseline = wallet_baseline_age = is_baseline_fresh = None
    _HAVE_ONCHAIN = False

try:  # pragma: no cover - zależne od ml/
    from ml.ml_base.market_regime import latest_regime_snapshot, regime_summary
    from ml.ml_base.adaptive_strategy import get_latest_recommendation, is_kill_switch_active
    from ml.ml_base.store import list_strategy_manifests, rejections_summary, regime_coverage
    from ml.ml_base.model_registry import get_champion, list_models
    from ml.ml_base.parameter_optimizer import get_active_config
    _HAVE_STRATEGY_INTEL = True
except Exception:  # pragma: no cover - ml niedostępne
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
except Exception:  # pragma: no cover - panel nadal działa bez ML
    CopyWatchlist = None
    LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE = "kol", "smart_money", "whale"
    _HAVE_WATCHLIST = False

try:
    import memory
    _HAVE_MEMORY = True
except Exception:  # pragma: no cover - panel nadal działa bez pamięci
    memory = None
    _HAVE_MEMORY = False

try:
    from ml.ml_base import scan_events as _scan_events_mod
    from ml.ml_base.scan_events import scanner_summary as _scanner_summary
    _HAVE_SCAN_EVENTS = True
except Exception:  # pragma: no cover - panel działa też bez ML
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


def config_get(key, default=""):
    """Czyta .env na bieżąco - zmiana z panelu działa bez restartu panelu."""
    if key in settings_admin.SCHEMA:
        stored = settings_admin.export().get(key) if _settings_readable() else None
        if stored not in (None, ""):
            return stored
    values = SETUP.read_env(ENV_FILE)
    value = values.get(key)
    if value not in (None, ""):
        return value
    return os.getenv(key, default)

# --- czytanie plików bota -------------------------------------------------

def path(name):
    return name if os.path.isabs(name) else os.path.join(ROOT, name)


def num(x, default=0.0):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else default
    except (TypeError, ValueError):
        return default


def read_json(name, default):
    """Bot pisze stan zwykłym open(...,'w'), więc trafiamy też na plik w połowie
    zapisu. Trzy szybkie próby wystarczą - w najgorszym razie jeden pusty tick."""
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
    """Cały plik, z cache po (mtime, size) - CSV rośnie, a panel odświeża się co 3 s."""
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
    """Historia PAPER z ledgera (tylko odczyt). Zwraca (wiersze, błędy).

    Wiersze mają ten sam kształt co dawny CSV, plus ``trade_id``. Brak ledgera
    to pusta historia, a panel dalej działa.
    """
    try:
        from ml.ml_base.trade_repository import SqliteTradeRepository, default_ledger_path
        path_ = default_ledger_path()
        if not path_.is_file():
            return [], []
        with SqliteTradeRepository(path_, read_only=True) as repo:
            rows = repo.history_rows("PAPER")
    except Exception as exc:
        return [], [f"ledger niedostępny: {exc}"]
    return [dict(r, _ordinal=i + 1) for i, r in enumerate(rows)], []


def read_live_rows():
    """Historia LIVE z ledgera (tylko odczyt), w kształcie dawnego dex_live_trades.csv."""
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
                arm=r.get("arm", ""), name=r.get("name", ""),
                sol_in=num(r.get("sol_in")), sol_out=num(r.get("sol_out")),
                pnl_sol=num(r.get("pnl_sol")), reason=r.get("reason", ""))


def champion_from(rows):
    """Reuse silnika zamiast kopiować progi championa (MIN_N/WINDOW/median)."""
    if not rows:
        return None
    try:
        import dex_bot
    except (Exception, SystemExit):
        return None                    # np. zły LIVE_MODE w .env - panel ma dalej działać
    try:
        eng = dex_bot.Engine(persist=False)
        eng.trades = rows
        return eng.champion()
    except Exception:
        return None


def trail_candles(trail, bucket=60):
    """Ślad cen bota [[ts, price], ...] -> świece minutowe [ts, o, h, l, c, 0] dla wykresu."""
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


_STATE_CACHE = {}              # include_copy -> (czas, JSON); odświeżenia z kilku kart liczą się raz
_STATE_CACHE_LOCK = threading.Lock()
STATE_CACHE_TTL = 2.0
STATE_TRADES_SHOWN = 200       # tabela pokazuje najnowsze; statystyki (n, win, pnl) liczone z całości


def state_json(include_copy=False):
    now = time.time()
    with _STATE_CACHE_LOCK:
        hit = _STATE_CACHE.get(include_copy)
        if hit and now - hit[0] < STATE_CACHE_TTL:
            return hit[1]
        snap = snapshot(include_copy)
        snap["paper"]["trades"] = snap["paper"]["trades"][:STATE_TRADES_SHOWN]
        if snap.get("copy_trading") is None:
            snap.pop("copy_trading", None)         # brak klucza = panel zostawia poprzednie dane copy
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


def _stage_payload():
    if config_get("LIVE_STAGE", "").strip() in ("", "0"):
        return {"enabled": False}
    st = live_stage.StageState(_stage_file())
    return dict(enabled=True, stage=st.stage, caps=live_stage.STAGES[st.stage]._asdict(),
                clean_streak=st.clean_streak, clean_needed=live_stage.CLEAN_TRADES_FOR_PROMOTION,
                top_stage=st.stage >= max(live_stage.STAGES),
                promotion_suggested=st.promotion_suggested())


def _promote_stage():
    """Potwierdzenie awansu przez człowieka; bot podejmie nowy etap przy następnym starcie."""
    if not _stage_payload()["enabled"]:
        return {"ok": False, "stage": 0, "msg": "drabina etapów wyłączona (LIVE_STAGE)"}
    st = live_stage.StageState(_stage_file())
    ok = st.confirm_promotion()
    if ok:
        st.save()
    return {"ok": ok, "stage": st.stage,
            "msg": "etap podniesiony; zacznie działać po restarcie bota" if ok
            else "awans nie jest teraz sugerowany"}


def snapshot(include_copy=True):
    state = read_json(STATE_FILE, {}) or {}
    positions, now = [], time.time()
    for key, p in (state.get("pos") or {}).items():
        entry, last = num(p.get("entry")) or num(p.get("ref")), num(p.get("last_price"))
        pnl = (last / entry - 1) * 100 if entry > 0 and last > 0 else None
        positions.append(dict(
            arm=p.get("arm") or key.rsplit("|", 1)[-1],
            name=p.get("name") or "?",
            entry=entry, last=last or None,
            pnl_pct=round(pnl, 2) if pnl is not None else None,
            age_min=round((now - num(p.get("t0"))) / 60, 1) if p.get("t0") else None,
            real=bool(p.get("real")),
            sol_in=p.get("sol_in"),
            mint=p.get("mint"),
            pool=p.get("pool") or key.split("|", 1)[0],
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
    demo_start = num(config_get("DEMO_START_USD", "1000"))
    trade_usd = num(config_get("TRADE_USD", "10"))
    # Otwarte pozycje rezerwują kapitał natychmiast - pieniądze "znikają" przy wejściu,
    # a wracają (z PnL) dopiero po zamknięciu.
    open_cost = sum(num(p.get("usd") or trade_usd) for p in (state.get("pos") or {}).values()
                    if not p.get("real"))
    deposited = paper_wallet.deposits_total(paper_wallet.wallet_file(path(STATE_FILE)))
    cash = paper_wallet.free_cash(demo_start, deposited, open_cost, total_pnl)
    paper_sum = dict(
        deposited_usd=round(deposited, 2),
        n=len(paper),
        win=round(100 * sum(1 for x in pnls if x > 0) / len(pnls), 1) if pnls else None,
        pnl_usd=round(total_pnl, 2),
        equity_usd=round(cash, 2),
        cash_usd=round(cash, 2),
        open_cost_usd=round(open_cost, 2),
        start_usd=demo_start,
        return_pct=round(total_pnl / demo_start * 100, 2) if demo_start else None,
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
        rpc_label="publiczny" if rpc in ("", SETUP.PUBLIC_RPC) else SETUP.mask(rpc),
        wallet=os.path.basename(wallet_path) if wallet_path else ("base58" if wallet_b58 else ""),
        jupiter=bool(config_get("JUPITER_API_KEY", "")),
        dexscreener=bool(config_get("DEXSCREENER_API_KEY", "")),
        rugcheck=bool(config_get("RUGCHECK_API_KEY", "")),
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
        state_age=state_age, champion=champion_from(paper),
        live_net=round(num(state.get("live_net")), 6),
        fx=_fx_payload(), stage=_stage_payload(), shadow=_shadow_payload(),
        positions=positions, paper=paper_sum,
        live=dict(trades=live),
        memory=lessons[:40], logs=list(BOT.logs),
        configured=configured, config=config,
        wallet=wallet, onchain=onchain, watched_wallets=watched_wallets,
        copy_trading=copy_trading, rpc_health=rpc_health, provider_health=provider_health,
        scanner=scanner, strategy_intelligence=strategy_intelligence,
    )


def _onchain_payload() -> dict:
    """Dane wywiadu łańcuchowego (Stage 9) - tylko do odczytu."""
    if not _HAVE_ONCHAIN:
        return {"available": False}
    try:
        summ = onchain_summary() or {}
        latest = None
        # Najnowszy mityng, jeśli mamy jakiś snapshot - bez adresu nie ma co
        # szukać, więc pokazujemy tylko podsumowanie agregowane.
        return {"available": True, **summ}
    except Exception:  # pragma: no cover - nie może zepsuć panelu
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
        return {"available": False, "msg": "nieprawidłowy adres"}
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
    """Dane śledzenia portfela (Stage 10) - tylko do odczytu."""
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
    except Exception:  # pragma: no cover - nie może zepsuć panelu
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
        live = {"available": False, "status": "LIVE_DISABLED", "orders": []}
        try:
            from ml.ml_base.copy_paper import PaperPositionManager
            pm = PaperPositionManager()
            paper = {"available": True, "positions": pm.positions(),
                     "fills": pm.fills(limit=100), "summary": pm.summary()}
        except Exception:
            pass
        try:
            from ml.ml_base.copy_live import LiveExecutionAdapter, LiveKillSwitch
            live_adapter = LiveExecutionAdapter()
            h = live_adapter.health()
            live = {
                "available": True,
                "status": "LIVE_ARMED" if h["live_ready"] else "LIVE_DISABLED",
                "reason": ", ".join(h["reasons"]) if h["reasons"] else None,
                "key_status": h["key_status"],
                "orders": live_adapter.list_orders(limit=100),
                "reconciliations": live_adapter.list_reconciliations(limit=100),
                "kill_switch_active": LiveKillSwitch().is_active(),
            }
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
            "live_status": live["status"],
            "live": live,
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


_MARKET_DATA_HEALTH = {
    "geckoterminal": {"provider": "geckoterminal", "status": "UNKNOWN", "last_success": None,
                      "last_error": None, "consecutive_failures": 0, "stale": True},
    "dexscreener": {"provider": "dexscreener", "status": "UNKNOWN", "last_success": None,
                    "last_error": None, "consecutive_failures": 0, "stale": True},
}


def _record_market_data_health(provider, ok, status_code=None, error=None, latency_ms=None):
    p = str(provider or "").lower()
    if p not in _MARKET_DATA_HEALTH:
        _MARKET_DATA_HEALTH[p] = {"provider": p, "status": "UNKNOWN", "last_success": None,
                                   "last_error": None, "consecutive_failures": 0, "stale": True}
    h = _MARKET_DATA_HEALTH[p]
    now = time.time()
    if ok:
        h["status"] = "OK"
        h["last_success"] = now
        h["last_error"] = None
        h["consecutive_failures"] = 0
        h["stale"] = False
    else:
        h["consecutive_failures"] = int(h.get("consecutive_failures") or 0) + 1
        h["last_error"] = str(error or "")[:160] or (f"HTTP {status_code}" if status_code else "unknown")
        if status_code == 429:
            h["status"] = "RATE_LIMITED"
        elif status_code and int(status_code) >= 500:
            h["status"] = "DEGRADED"
        elif error and "dns" in str(error).lower():
            h["status"] = "DNS_FAILURE"
        else:
            h["status"] = "DOWN" if h["consecutive_failures"] >= 2 else "DEGRADED"
        h["stale"] = True
    if latency_ms is not None:
        h["last_latency_ms"] = latency_ms
    return dict(h)


def _provider_health_payload(rpc_health: dict = None) -> dict:
    """Provider health panel (C4/D1): RPC, market data, wallet data."""
    if rpc_health is None:
        rpc_health = RPC_MANAGER.health_snapshot() if RPC_MANAGER is not None else {
            "active": None, "active_label": "not configured", "failover_count": 0, "providers": []
        }
    out = {"rpc": rpc_health, "market_data": {}, "wallet_data": {}}
    # Market data sources (per capability, never RPC substitutes).
    market_sources = {name: dict(info) for name, info in _MARKET_DATA_HEALTH.items()}
    out["market_data_sources"] = market_sources
    out["capabilities"] = {
        "solana_rpc": {
            "status": "OK" if (rpc_health.get("providers") and any(p.get("status") == "healthy" for p in rpc_health.get("providers", []))) else ("DOWN" if rpc_health.get("providers") else "UNKNOWN"),
            "active": rpc_health.get("active"),
            "failover_count": rpc_health.get("failover_count", 0),
        },
        "geckoterminal": market_sources.get("geckoterminal", {"status": "UNKNOWN"}),
        "dexscreener": market_sources.get("dexscreener", {"status": "UNKNOWN"}),
    }
    try:
        if _HAVE_ONCHAIN and onchain_summary is not None:
            summ = onchain_summary() or {}
            out["market_data"] = {
                "available": True,
                "last_success": summ.get("last_success"),
                "last_error": summ.get("last_error"),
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
    try:
        if _HAVE_ONCHAIN and onchain_summary is not None:
            summ = onchain_summary() or {}
            out["market_data"] = {
                "available": True,
                "last_success": summ.get("last_success"),
                "last_error": summ.get("last_error"),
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
        return {"ok": False, "msg": "nieprawidłowy mint (base58, 32–44 znaki)", "available": False}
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
        return {"ok": False, "msg": "brak id pozycji", "available": False}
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
        return {"ok": False, "msg": "nie znaleziono pozycji", "available": False, "id": position_id}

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

    # Najnowsze najpierw (exit_time malejąco), dopiero potem paginacja.
    # Sort jest stabilny, więc transakcje z tym samym czasem zachowują kolejność pliku.
    out.sort(key=lambda t: _ts(t.get("exit_time")) or 0.0, reverse=True)
    total = len(out)
    page = out[offset:offset + limit]
    pnls = [float(r.get("pnl_usd") or 0) for r in out]
    total_pnl = sum(pnls)
    wins = sum(1 for r in out if float(r.get("pnl_pct") or 0) > 0)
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
        return {"available": False, "msg": "brak transakcji", "mode": mode}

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
        # GeckoTerminal niedostępny (np. 429): świece z własnych cen bota, jeśli je zapisał.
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
        "details": trade,
    }

# Backwards-friendly aliases.
_trade_history_chart_payload = _trade_chart_payload
_closed_trade_chart_payload = _trade_chart_payload
_history_chart_payload = _trade_chart_payload

def _strategy_intelligence_payload() -> dict:
    """Read-only snapshot of Strategy Intelligence (Stage: Etap C)."""
    if not _HAVE_STRATEGY_INTEL:
        return {"available": False}
    out = {"available": True}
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
    """Add/import or remove watched addresses; never fetches or trades."""
    if not _HAVE_WATCHLIST:
        return False, "moduł listy portfeli niedostępny", {}
    action = str(payload.get("action") or "import")
    watchlist = CopyWatchlist()
    if action == "remove":
        address = str(payload.get("address") or "").strip()
        if not address:
            return False, "podaj adres portfela", {}
        removed = watchlist.remove(address)
        return removed, "portfel usunięty" if removed else "portfela nie ma na liście", {}

    label = str(payload.get("label") or LABEL_SMART_MONEY)
    if label not in (LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE):
        return False, "nieprawidłowa etykieta portfela", {}
    raw_addresses = payload.get("addresses", "")
    if not isinstance(raw_addresses, str):
        return False, "adresy muszą być tekstem", {}
    addresses = list(dict.fromkeys(
        line.strip() for line in raw_addresses.replace(",", "\n").splitlines()
        if line.strip()
    ))
    if not addresses:
        return False, "wklej co najmniej jeden adres", {}
    # Solana public keys use base58 and are 32–44 chars. Reject malformed rows
    # as a batch so a typo does not silently create a partial import.
    alphabet = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
    if any(not 32 <= len(address) <= 44 or not set(address) <= alphabet
           for address in addresses):
        return False, "nieprawidłowy adres Solana (base58, 32–44 znaki)", {}
    note = str(payload.get("note") or "").strip()[:200] or None
    for address in addresses:
        watchlist.add(address, label=label, enabled=True, note=note)
    return True, f"zaimportowano {len(addresses)} portfeli do listy obserwowanych", {
        "imported": len(addresses),
    }

# --- proces bota ----------------------------------------------------------

class Bot:
    """Panel startuje bota jako osobny proces - dokładnie to samo, co ręczne
    `python dex_bot.py`, tylko z przechwyconym wyjściem."""

    def __init__(self):
        self.proc = None
        self.logs = deque(maxlen=500)
        self.lock = threading.Lock()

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
        self.pump(f"GUI: proces zakończony (kod {proc.wait()})")

    def start(self):
        with self.lock:
            if self.running():
                return False, f"już działa (PID {self.proc.pid})"
            pids = external_pids()
            if pids:
                return False, f"bot już działa poza panelem (PID {pids[0]})"
            cmd = self.command()
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, env=os.environ.copy())
            except Exception as e:
                return False, f"nie mogę wystartować: {e}"
            self.pump("GUI: start " + " ".join(cmd))
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
            return True, f"uruchomiony (PID {self.proc.pid})"

    def stop(self):
        with self.lock:
            if not self.running():
                return False, "bot nie działa z panelu"
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
            return True, "zatrzymany"


BOT = Bot()


def external_pids():
    """Bot uruchomiony z terminala poza panelem - żeby nie odpalić drugiego
    procesu na tych samych plikach stanu. Linux: /proc, bez zależności."""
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
        return None, f"{label} musi być liczbą"
    if not (v > 0) or v != v or v == float("inf"):
        return None, f"{label} musi być większe od zera"
    return f"{v:g}", ""


def save_setup(data):
    """Zapisuje konfigurację z panelu. Zwraca (ok, komunikat, dodatki)."""
    if not isinstance(data, dict):
        return False, "zły format danych", {}

    mode = str(data.get("mode") or "quote").strip().lower()
    if mode not in ("quote", "live"):
        return False, "nieznany tryb", {}

    current = SETUP.read_env(ENV_FILE)
    rpc_mode = str(data.get("rpc_mode") or "public")
    warning = ""
    if rpc_mode in ("custom", "preset"):
        rpc = str(data.get("rpc_url") or "").strip() or current.get("SOLANA_RPC", "")
        if not rpc.startswith(("http://", "https://")):
            return False, "URL RPC musi zaczynać się od http:// lub https://", {}
        if rpc != SETUP.PUBLIC_RPC:
            ok, why = SETUP.valid_rpc(rpc)
            if not ok:
                warning = f"RPC nie odpowiedział ({why}) - zapisano mimo to"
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
                              "saldo demo")
        if err:
            return False, err, {}
        values["TRADE_USD"] = trade
        values["DEMO_START_USD"] = demo

    wallet_pub = ""
    if mode == "live":
        if str(data.get("confirm") or "").strip().upper() != "YES":
            return False, "tryb live: wpisz YES w polu potwierdzenia", {}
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
            return False, "tryb live wymaga portfela (plik JSON albo klucz base58)", {}

    jupiter = str(data.get("jupiter") or "").strip()
    if jupiter:
        values["JUPITER_API_KEY"] = jupiter
    values["X_VERIFY_REQUIRED"] = (
        "true" if data.get("x_verify_required") else "false"
    )
    x_bearer = str(data.get("x_bearer_token") or "").strip()
    if x_bearer:
        values["X_BEARER_TOKEN"] = x_bearer

    # --- Klucze API źródeł danych (opcjonalne) ---
    ds_key = str(data.get("dexscreener_api_key") or "").strip()
    if ds_key:
        values["DEXSCREENER_API_KEY"] = ds_key
    rc_key = str(data.get("rugcheck_api_key") or "").strip()
    if rc_key:
        values["RUGCHECK_API_KEY"] = rc_key

    # --- Doradca AI ---
    ai_mode = str(data.get("ai_mode") or "off").strip().lower()
    if ai_mode not in ("off", "veto", "helper"):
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
            return False, "max pozycja musi być liczbą", {}
        if v < 0 or v != v or v == float("inf"):
            return False, "max pozycja nie może być ujemna", {}
        values["MAX_POSITION_USD"] = f"{v:g}"

    for field, env_key, label in (
        ("min_age", "MIN_AGE_MIN", "min. wiek tokena"),
        ("min_liq", "MIN_LIQ", "min. płynność"),
        ("scan_sec", "SCAN_SEC", "skan co"),
        ("risk_mult", "MAX_RISK_MULT", "max mnożnik ryzyka"),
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
    for key in settings_admin.SCHEMA:   # jedna prawda: .env i magazyn ustawień zgodne
        if key not in values:
            continue
        try:
            settings_admin.update({key: values[key]}, "setup")
        except Exception as e:       # nieprawidłowa dla magazynu: niech wygra nowy .env
            print(f"ustawienia: {key} poza zakresem magazynu, czyszczę nadpisanie ({e})", flush=True)
            try:
                settings_admin.clear(key, "setup")
            except Exception:
                pass

    # Natychmiast dla panelu i dla procesu bota startowanego po tej zmianie.
    for key, value in values.items():
        if value == "":
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    msg = "zapisano .env"
    if mode == "live" and wallet_pub:
        msg += f" · portfel {wallet_pub}"
    if warning:
        msg += " · " + warning

    restarted = False
    if BOT.running():
        BOT.stop()
        restarted, bot_msg = BOT.start()
        msg += " · bot: " + bot_msg
    elif external_pids():
        msg += " · bot działa poza panelem, zrestartuj go ręcznie"
    else:
        msg += " · bot zatrzymany, kliknij Start"

    return True, msg, {"restarted": restarted, "warning": warning, "wallet": wallet_pub}

# --- HTTP ----------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "cryptobot-gui"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass                                  # polling co 3 s nie zaśmieca terminala

    def _send(self, body, ctype, code=200):
        data = body.encode("utf-8")
        gz = len(data) > 1024 and "gzip" in self.headers.get("Accept-Encoding", "")
        if gz:                                      # JSON i HTML kurczą się ~10x: kluczowe na telefonie
            data = gzip.compress(data, 5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code)

    def _auth_ok(self):
        if not GUI_AUTH_TOKEN:
            # Bez tokenu tylko lokalny Host: blokuje DNS rebinding (obca strona z domeną wskazującą na 127.0.0.1).
            host = (self.headers.get("Host") or "").strip().lower()
            host = host[:host.index("]") + 1] if host.startswith("[") else host.split(":")[0]
            return not host or host in _ALLOWED_HOSTS
        sent = self.headers.get("Authorization", "").strip()
        return any(hmac.compare_digest(sent.encode(), ("Bearer " + t).encode())
                   for t in (GUI_AUTH_TOKEN, SESSION_TOKEN))

    def _deny(self):
        if GUI_AUTH_TOKEN:
            self._json({"ok": False, "msg": "brak autoryzacji"}, 401)
        else:
            self._json({"ok": False, "msg": "Host niedozwolony: otwórz panel przez localhost albo ustaw "
                                            "GUI_ALLOWED_HOSTS (lub GUI_AUTH_TOKEN)"}, 403)

    def _admin_ok(self):
        """Na razie każdy jest administratorem; to jedyne miejsce, które zaostrzy system użytkowników."""
        ok = True
        if not ok:
            self._json({"ok": False, "msg": "brak uprawnień"}, 403)
        return ok

    def _read_small(self, limit=4096):
        """Treść żądania do ``limit`` bajtów; większa = ValueError (nie zostawiamy reszty w gnieździe)."""
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= limit:
            self.close_connection = True
            raise ValueError("za duże żądanie")
        return self.rfile.read(n)

    def do_GET(self):
        if not self._auth_ok():
            self._deny()
            return
        route = self.path.split("?")[0]
        if route in ("/", "/index.html"):
            # Sama powłoka strony, bez danych: otwiera się od razu, dane dociąga /api/state.
            page = (HTML.replace("__REFRESH__", str(REFRESH_MS))
                        .replace("__INITIAL_DATA__", "null"))
            self._send(page, "text/html; charset=utf-8")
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
            limit_raw = (qs.get("limit") or ["50"])[0]
            try:
                limit = int(limit_raw)
            except (TypeError, ValueError):
                self._json({"ok": False, "msg": "nieprawidłowy limit"}, 400)
                return
            if limit < 1 or limit > 200:
                limit = max(1, min(limit, 200))
            stage = (qs.get("stage") or ["all"])[0]
            if stage not in ("all", "discovered", "evaluated", "rejected", "shortlisted", "entered"):
                self._json({"ok": False, "msg": "nieprawidłowy stage"}, 400)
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
                    self._json({"ok": False, "msg": "nieprawidłowy before"}, 400)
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
        elif route == "/api/state":
            copy = "copy" in parse_qs(urlparse(self.path).query)
            self._send(state_json(copy), "application/json; charset=utf-8")
        elif route == "/api/wallets":
            self._json(_wallets_list_payload())
        elif route.startswith("/api/wallets/"):
            addr = route[len("/api/wallets/"):]
            addr = unquote(addr).strip()
            if not _valid_solana_address(addr):
                self._json({"ok": False, "msg": "nieprawidłowy adres Solana (base58, 32–44 znaki)"}, 400)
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
        elif route in ("/api/trades", "/api/trade-history", "/api/trade_history"):
            qs = parse_qs(urlparse(self.path).query)
            filters = {
                "limit": (qs.get("limit") or ["100"])[0],
                "offset": (qs.get("offset") or ["0"])[0],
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
                self._json({"ok": True, "settings": settings_admin.get_all()})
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
            self._json({"ok": False, "msg": "nie ma takiego adresu"}, 404)

    def do_POST(self):
        if not self._auth_ok():
            self._deny()
            return
        # Custom header = prosty CSRF guard: obca strona nie wyśle go bez preflightu,
        # a my nie odpowiadamy na OPTIONS/CORS.
        if self.headers.get("X-GUI") != "1":
            self._json({"ok": False, "msg": "brak nagłówka X-GUI"}, 403)
            return
        _STATE_CACHE.clear()                       # po akcji (wpłata, start, zapis) pokaż świeży stan
        if self.path in ("/api/admin/reset/ml-events", "/api/admin/reset/ml-evaluations",
                         "/api/admin/reset/ml-adaptive"):
            if not self._admin_ok():
                return
            try:
                payload = json.loads(self._read_small() or b"{}")
                if payload.get("apply") and (BOT.running() or external_pids()):
                    raise RuntimeError("zatrzymaj bota przed resetem ML")
                from settings_admin import maintenance
                scope = {"ml-events": "events", "ml-evaluations": "evaluations",
                         "ml-adaptive": "adaptive"}[self.path.rsplit("/", 1)[1]]
                out = maintenance.reset_ml_events(apply=bool(payload.get("apply")),
                                                  confirm=str(payload.get("confirm") or ""), scope=scope)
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
                if payload.get("apply") and (BOT.running() or external_pids()):
                    raise RuntimeError("zatrzymaj bota przed resetem PAPER")
                from settings_admin import maintenance
                out = maintenance.reset_paper(apply=bool(payload.get("apply")),
                                              confirm=str(payload.get("confirm") or ""))
            except Exception as e:                      # w tym odmowa blokady zapisu ledgera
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
                restart = settings_admin.update(
                    payload.get("changes") if isinstance(payload, dict) else None, "owner")
            except (ValueError, UnicodeDecodeError) as e:   # w tym SettingsError
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            self._json({"ok": True, "restart_required": restart})
            return
        if self.path == "/api/stage/promote":
            self._json(_promote_stage())
            return
        if self.path == "/api/start":
            ok, msg = BOT.start()
        elif self.path == "/api/stop":
            ok, msg = BOT.stop()
        elif self.path == "/api/setup":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "zły rozmiar danych"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._json({"ok": False, "msg": "zły JSON"}, 400)
                return
            ok, msg, extra = save_setup(payload)
            self._json({"ok": ok, "msg": msg, **extra}, 200 if ok else 400)
            return
        elif self.path == "/api/deposit":
            try:
                payload = json.loads(self._read_small() or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "zły JSON"}, 400)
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
                self._json({"ok": False, "msg": "zły rozmiar danych"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "zły JSON"}, 400)
                return
            if not isinstance(payload, dict):
                self._json({"ok": False, "msg": "oczekiwano obiektu JSON"}, 400)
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
                self._json({"ok": False, "msg": "zły rozmiar danych"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"ok": False, "msg": "zły JSON"}, 400)
                return
            action = str(payload.get("action") or "").strip().lower()
            # Live may never be enabled through the GUI/API.
            if "live" in action and action not in ("kill_live", "live_kill"):
                self._json({"ok": False, "msg": "LIVE cannot be enabled from GUI/API"}, 400)
                return
            try:
                from ml.ml_base.copy_trading import (
                    set_copy_module_status, set_copy_wallet_status)
                from ml.ml_base.store import DEFAULT_DB
                if action == "pause_module":
                    result = set_copy_module_status("PAUSED", reason=str(payload.get("reason") or ""))
                elif action == "resume_module":
                    result = set_copy_module_status("ACTIVE", reason=str(payload.get("reason") or ""))
                elif action == "emergency_stop":
                    result = set_copy_module_status("EMERGENCY", reason=str(payload.get("reason") or ""))
                elif action in ("pause_wallet", "resume_wallet"):
                    result = set_copy_wallet_status(
                        str(payload.get("address") or "").strip(),
                        "PAUSED" if action == "pause_wallet" else "ACTIVE")
                elif action in ("kill_live", "live_kill"):
                    from ml.ml_base.copy_live import LiveKillSwitch
                    LiveKillSwitch(db_path=DEFAULT_DB).activate(
                        str(payload.get("reason") or "gui kill switch"), "gui")
                    result = {"kill_switch": "ACTIVE"}
                else:
                    self._json({"ok": False, "msg": "nieznana akcja copy"}, 400)
                    return
            except Exception as e:
                self._json({"ok": False, "msg": f"błąd kontroli copy: {e}"}, 400)
                return
            self._json({"ok": True, "result": result})
            return
        elif self.path == "/api/ai_ask":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                self._json({"ok": False, "msg": "zły rozmiar danych"}, 400)
                return
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._json({"ok": False, "msg": "zły JSON"}, 400)
                return
            if not isinstance(payload, dict):
                self._json({"ok": False, "msg": "oczekiwano obiektu JSON"}, 400)
                return
            question = str(payload.get("question") or "").strip()
            system = str(payload.get("system") or "").strip() or None
            if not question:
                self._json({"ok": False, "msg": "brak pytania"}, 400)
                return
            try:
                import ai_advisor
                answer = ai_advisor.ask(question, system=system)
            except Exception as e:
                self._json({"ok": False, "msg": f"błąd AI: {e}"}, 500)
                return
            self._json({"ok": bool(answer), "answer": answer or "", "msg": "brak odpowiedzi od AI" if not answer else ""})
            return
        else:
            ok, msg = False, "nie ma takiej akcji"
        self._json({"ok": ok, "msg": msg}, 200 if ok else 409)

# --- strona ---------------------------------------------------------------

HTML = r"""<!doctype html>
<html lang="pl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>cryptobot</title>
<style>
:root{--bg:#0b0d12;--panel:#11141b;--line:#1d2230;--txt:#e6e9ef;--dim:#8b93a5;
      --pos:#4ade80;--neg:#f87171;--accent:#5b8cff;--active:#1a2340;--active-txt:#93b4ff;
      --sidebar:#0e1118;--topbar:#0e1118;--card:#11141b}
:root{color-scheme:dark}
*{box-sizing:border-box}
[hidden]{display:none !important}
tr.paper-row.selected{background:var(--active)}
body{margin:0;background:var(--bg);color:var(--txt);
     font:12px/1.4 "Inter",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
     display:grid;grid-template-columns:56px 1fr;grid-template-rows:44px 1fr;min-height:100vh}
.sidebar{grid-column:1;grid-row:1 / -1;position:sticky;top:0;height:100vh;background:var(--sidebar);border-right:1px solid var(--line);
         display:flex;flex-direction:column;align-items:center;padding:10px 0;gap:6px;z-index:4}
.sidebar button{width:40px;height:40px;border:1px solid transparent;border-radius:8px;background:transparent;
                color:var(--dim);font-size:11px;font-weight:700;cursor:pointer;display:flex;align-items:center;
                justify-content:center}
.sidebar button:hover{color:var(--txt);border-color:var(--line)}
.sidebar button.active{color:var(--active-txt);background:var(--active);border-color:var(--accent)}
.sidebar .spacer{flex:1}
header{grid-column:2;display:flex;flex-wrap:nowrap;overflow-x:auto;white-space:nowrap;gap:12px;align-items:center;justify-content:space-between;
       padding:10px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;
       background:var(--topbar);backdrop-filter:blur(6px);z-index:3;height:44px;box-sizing:border-box}
h1{font-size:14px;margin:0;letter-spacing:.3px}
h2{font-size:10px;text-transform:uppercase;letter-spacing:.12em;color:var(--dim);margin:0 0 8px}
main{grid-column:2;padding:12px;max-width:none;margin:0;min-width:0}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;min-width:0}
.card .k{font-size:9px;color:var(--dim);text-transform:uppercase;letter-spacing:.08em}
.card .v{font-size:18px;font-weight:600;font-variant-numeric:tabular-nums;margin-top:2px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.card .s{font-size:10px;color:var(--dim)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;
        padding:0;margin:0;overflow:hidden;min-width:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:12px}
th{text-align:left;color:var(--dim);font-weight:500;font-size:9px;text-transform:uppercase;
   letter-spacing:.06em;padding:4px 8px;border-bottom:1px solid var(--line);white-space:nowrap;position:sticky;top:0;background:var(--card)}
td{padding:4px 8px;border-bottom:1px solid rgba(29,34,48,.55);white-space:nowrap;height:30px}
tr:last-child td{border-bottom:0}
.num{text-align:right}
.pos{color:var(--pos)}.neg{color:var(--neg)}.dim{color:var(--dim)}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:10px;font-weight:700;
       border:1px solid var(--line);background:#0f1420}
.badge.live{color:var(--neg);border-color:#5c2330}
.badge.quote{color:#ffc857;border-color:#54441c}
.badge.off{color:var(--pos);border-color:#1e4a33}
button{background:#1a2233;color:var(--txt);border:1px solid var(--line);border-radius:8px;
       padding:6px 12px;font:inherit;cursor:pointer;font-size:12px}
button:hover:not(:disabled){border-color:var(--accent)}
button:disabled{opacity:.4;cursor:not-allowed}
button.danger:hover:not(:disabled){border-color:var(--neg);color:var(--neg)}
button.sort-btn{background:transparent;color:inherit;border:0;border-radius:0;padding:0;font:inherit}
button.sort-btn:hover:not(:disabled){border-color:transparent;color:var(--txt)}
button.sort-btn:focus-visible{outline:1px solid var(--accent);outline-offset:2px}
.sort-mark{display:inline-block;width:1em;text-align:center;color:var(--accent)}
label.chk{font-size:12px;color:var(--dim);display:inline-flex;gap:5px;align-items:center}
#msg{font-size:12px;color:var(--dim);min-width:110px;max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:none}
pre#logs{margin:0;max-height:260px;overflow:auto;color:#aab6c8;
         font:11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
         white-space:pre-wrap;word-break:break-word}
.empty{color:var(--dim);font-size:12px;padding:8px 2px}
button.primary{background:#1d2f57;border-color:#31508f}
.modal{position:fixed;inset:0;background:rgba(5,8,13,.72);display:flex;align-items:flex-start;
       justify-content:center;padding:5vh 16px;z-index:10;overflow:auto}
.modal[hidden]{display:none}
.modal .box{width:min(620px,96vw);background:var(--panel);border:1px solid var(--line);
            border-radius:12px;padding:16px 18px;box-shadow:0 18px 50px rgba(0,0,0,.5)}
.field{display:grid;gap:4px;margin-bottom:10px}
.field label{font-size:10px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em}
.field input,.field select{background:#0b0f17;border:1px solid var(--line);border-radius:7px;
                           color:var(--txt);padding:7px 9px;font:inherit;width:100%}
.field input:focus,.field select:focus{outline:none;border-color:var(--accent)}
.two{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.hint{font-size:11px;color:var(--dim);margin:-2px 0 10px}
.warn{font-size:11px;color:#ffc857;margin-bottom:10px}
.modal .actions{display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap}
#s_msg{font-size:12px;min-height:18px;margin-top:8px}
.steps{display:flex;gap:6px;margin:8px 0 14px;padding-bottom:10px;border-bottom:1px solid var(--line);overflow:auto}
.step{font-size:11px;color:var(--dim);padding:6px 10px;border:1px solid transparent;border-radius:6px;background:#0f1420;white-space:nowrap;cursor:pointer;user-select:none}
.step.active{color:var(--accent);border-color:var(--accent);background:#162038}
.setup-step{display:none}
.setup-step.active{display:block}
.details-block{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin:10px 0}
.details-block summary{padding:0;margin:0;list-style:none;outline:none}
.details-block summary::-webkit-details-marker{display:none}
.button.ghost,button.ghost{background:transparent;border-color:transparent;color:var(--txt);padding:6px 14px}
button.ghost:hover:not(:disabled){background:#162038;border-color:var(--line)}
#s_summary{font-size:13px;line-height:1.6;color:var(--txt);background:#0f1420;border:1px solid var(--line);border-radius:8px;padding:12px;margin-top:10px}
#s_summary .k{color:var(--dim)}
#s_summary .v{color:var(--accent);font-weight:600}
.sidebar .nav-label{display:none}
.view{display:none}
.view.active{display:block}
#global_search{background:#11141b;border:1px solid #232938;color:#e6e9ef;border-radius:8px;padding:6px 8px;width:180px}
#global_search:focus{outline:2px solid var(--accent);outline-offset:2px;border-color:var(--accent)}
@media (max-width:900px){
  body{grid-template-columns:1fr;grid-template-rows:auto 1fr}
  header,main{grid-column:1}
  header{height:auto;min-height:44px;flex-direction:column;align-items:stretch;gap:8px;overflow:visible;white-space:normal}
  header>div{flex-wrap:wrap;justify-content:flex-start}
  .span2{grid-column:auto}
  .sidebar{position:fixed;top:auto;bottom:0;left:0;right:0;height:52px;flex-direction:row;
           border-right:0;border-top:1px solid var(--line);padding:0 6px;justify-content:space-around}
  .sidebar .spacer{display:none}
  main{padding-bottom:68px;padding-left:8px;padding-right:8px}
  .grid{grid-template-columns:1fr}
  .cards{grid-template-columns:repeat(auto-fit,minmax(120px,1fr))}
  table{font-size:11px}
  .sc{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
  #global_search{width:100%;max-width:100%}
  .modal .box{width:calc(100vw - 24px);max-width:calc(100vw - 24px)}
}
@media (max-width:480px){
  .cards{grid-template-columns:1fr}
  .board{grid-template-columns:1fr}
  .board .span2{grid-column:auto}
  header h1{font-size:14px}
  .sidebar button{width:40px;height:40px}
}

/* ---- terminal panels (UI 2.0) ---- */
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.board{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:start}
.board .span2{grid-column:span 2}
section>h2{margin:0;padding:10px 12px;font-size:12px;font-weight:600;text-transform:none;letter-spacing:0;
           color:#aab2c5;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:8px}
section>.pad{padding:10px 12px}
.sc{overflow:auto;max-height:380px}
.sc.short{max-height:300px}
.sc table th{position:sticky;top:0;background:var(--card);z-index:1}
th,td{padding-left:10px;padding-right:10px}
.sidebar svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.sidebar button{width:44px;height:44px}
.sidebar button:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.b{display:inline-block;padding:1px 8px;border-radius:999px;font-size:10px;font-weight:600}
.b.g{background:#12301f;color:#4ade80}.b.r{background:#3a1717;color:#fca5a5}
.b.y{background:#3a2f12;color:#fcd34d}.b.x{background:#1c2130;color:#aab2c5}.b.p{background:#1a2340;color:#93b4ff}
textarea{background:#0b0f17;border:1px solid var(--line);border-radius:7px;color:var(--txt);padding:7px 9px;font:inherit;width:100%;resize:vertical}
textarea:focus{outline:none;border-color:var(--accent)}
.field input[type=search],#global_search{background:#11141b;border:1px solid #232938;color:var(--txt);border-radius:8px;padding:6px 10px;width:220px}
.soon{padding:28px 16px;text-align:center;color:var(--dim)}
.soon strong{display:block;color:var(--txt);font-size:13px;margin-bottom:6px}
.actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0}
.pill{padding:4px 10px;border:1px solid var(--line);border-radius:999px;background:transparent;color:var(--dim);cursor:pointer;font-size:11px}
.pill.active{background:var(--active);color:var(--active-txt);border-color:var(--accent)}
::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:#232938;border-radius:6px}
@media (max-width:1100px){.board{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.board .span2{grid-column:span 2}}
@media (max-width:900px){.board{grid-template-columns:minmax(0,1fr)}.board .span2{grid-column:auto}
  #global_search{width:140px}}

/* ---- design 2: czytelne liczby, jedno główne miejsce na pieniądze, wygoda na telefonie ---- */
:root{--bg:#0f1217;--panel:#161a22;--card:#161a22;--line:#262c38;--txt:#ece9e3;--dim:#9ba2af;
      --pos:#6fd6a0;--neg:#f2877b;--accent:#6aa7ff;--warn:#f2c46d;--active:#1d2a44;--active-txt:#a9c7ff;
      --sidebar:#12151c;--topbar:#12151c}
body{font:14px/1.5 "Segoe UI",system-ui,-apple-system,"Inter",Roboto,sans-serif}
main{padding:16px}
.cards{gap:14px;margin-bottom:14px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}
.card{padding:14px 16px;border-radius:14px}
.card .k{font-size:12px;text-transform:none;letter-spacing:0}
.card .v{font-family:inherit;font-size:24px;font-weight:650;letter-spacing:-.01em;margin-top:4px}
.card .s{font-size:12px;line-height:1.45;margin-top:4px}
.card.hero{grid-column:span 2;order:-1;background:#1a2030;border-color:#2c3550}
.card.hero .v{font-size:36px}
.card.hero.broke{background:#2a2216;border-color:#6b5524}
.card.hero.broke .s{color:var(--warn)}
.deposit{display:flex;gap:8px;margin-top:12px}
.deposit input{flex:1;min-width:0;background:var(--bg);border:1px solid var(--line);border-radius:10px;
               color:var(--txt);padding:10px 12px;font:inherit;font-size:16px}
.deposit input:focus{outline:2px solid var(--accent);outline-offset:1px}
.deposit button{min-height:44px;padding:0 20px;font-weight:600}
section{border-radius:14px}
section>h2{font-size:14px;font-weight:600;color:var(--txt);padding:12px 16px}
section>.pad{padding:12px 16px}
th{font-size:12px;text-transform:none;letter-spacing:0;font-weight:600;padding:8px 12px}
td{font-size:13px;padding:6px 12px;height:40px}
button{min-height:36px;font-size:14px;border-radius:10px}
.badge,.b{font-size:12px}
.pill{font-size:12px;padding:6px 12px}
#global_search,.field input[type=search]{font-size:14px;padding:8px 12px;border-radius:10px}
@media (max-width:900px){
  header{position:static;padding:10px 12px;gap:10px}
  #age,#ai_badge{display:none}
  header>div:last-child{display:grid !important;grid-template-columns:1fr 1fr 1fr;gap:8px}
  header>div:last-child #global_search{grid-column:1 / -1;order:-1}
  header>div:last-child #msg{display:none}
  header>div:last-child button{min-height:44px}
  header>div:last-child label.chk{justify-content:center;grid-column:1 / -1}
  main{padding:12px 10px 76px}
  .cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
  .card{padding:12px 14px}
  .card .v{font-size:20px}
  .card.hero .v{font-size:32px}
  td{height:46px}
  /* na telefonie tylko kolumny, które coś mówią: token, wynik, kwota, powód */
  table:has(#positions) :is(th,td):is(:nth-child(1),:nth-child(3),:nth-child(4),:nth-child(7)),
  table:has(#paper) :is(th,td):is(:nth-child(1),:nth-child(2),:nth-child(7)){display:none}
}
@media (max-width:480px){
  .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
}
</style>
</head>
<body>
<aside class="sidebar" aria-label="Nawigacja">
  <button class="nav active" data-view="ov" aria-label="Overview" title="Overview"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg></button>
  <button class="nav" data-view="sc" aria-label="Scanner" title="Scanner"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 12l6-6"/></svg></button>
  <button class="nav" data-view="wl" aria-label="Wallets" title="Wallets"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="6" width="18" height="13" rx="2"/><path d="M16 12h5"/></svg></button>
  <button class="nav" data-view="cp" aria-label="Copy Trading" title="Copy Trading"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M4 16V6a2 2 0 012-2h10"/></svg></button>
  <button class="nav" data-view="sr" aria-label="Security / On-chain" title="Security / On-chain"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/></svg></button>
  <button class="nav" data-view="lg" aria-label="Logs" title="Logs"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg></button>
  <div class="spacer"></div>
  <button class="nav" data-view="st" aria-label="Settings" title="Settings"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/></svg></button>
</aside>
<header>
  <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
    <h1>cryptobot</h1>
    <span id="mode" class="badge">—</span>
    <span id="ai_badge" class="badge" title="AI">AI: —</span>
    <span id="status" class="dim">…</span>
    <span id="age" class="dim"></span>
  </div>
  <div style="display:flex;align-items:center;gap:8px">
    <input id="global_search" type="search" placeholder="Szukaj tokena, minta, portfela…" aria-label="Szukaj">
    <span id="msg"></span>
    <select id="cur" aria-label="Waluta" title="Waluta wyświetlania (tylko podgląd)" onchange="setCur(this.value)"><option>SOL</option><option>USD</option><option>EUR</option></select>
    <button id="config">Konfiguracja</button>
    <button id="admin_open">Administracja</button>
    <button id="start">Start</button>
    <button id="stop" class="danger">Stop</button>
    <label class="chk"><input type="checkbox" id="auto" checked> auto</label>
  </div>
</header>
<div id="admin" class="modal" hidden>
  <div class="box">
    <h2>Administracja</h2>
    <div class="hint">Na razie każdy, kto widzi panel, jest administratorem (do czasu wprowadzenia użytkowników). Zmiany ustawień: bez restartu działają NTFY_*, reszta po restarcie bota.</div>
    <h3>Ustawienia</h3>
    <div id="a_settings"></div>
    <h3>Powiadomienia (ntfy)</h3>
    <div class="actions"><button id="a_ntfy_test">Wyślij test</button></div>
    <div id="a_ntfy_cfg" class="hint"></div>
    <div id="a_ntfy_events"></div>
    <pre id="a_ntfy" class="hint"></pre>
    <h3>Kopie zapasowe</h3>
    <div class="actions"><button id="a_backup">Utwórz kopię</button></div>
    <pre id="a_backups" class="hint"></pre>
    <h3>Reset</h3>
    <div class="field">
      <select id="a_scope">
        <option value="paper">PAPER (historia i pozycje papierowe)</option>
        <option value="ml-events">ML: zdarzenia treningowe</option>
        <option value="ml-evaluations">ML: oceny modeli</option>
        <option value="ml-adaptive">ML: historia adaptacji (bez aktywnego profilu)</option>
        <option value="config">Ustawienia (tylko nadpisania z panelu)</option>
      </select>
    </div>
    <div class="actions"><button id="a_preview">Podgląd</button></div>
    <pre id="a_reset" class="hint"></pre>
    <div class="field"><input id="a_confirm" autocomplete="off" placeholder="wpisz frazę z podglądu"></div>
    <div class="actions"><button id="a_apply" class="danger">Wykonaj reset</button></div>
    <div id="a_msg" class="hint"></div>
    <div class="actions"><button id="a_close">Zamknij</button></div>
  </div>
</div>
<div id="setup" class="modal" hidden>
  <div class="box">
    <h2>Konfiguracja — krok po kroku</h2>
    <div class="hint">Każdy krok zapisuje się do <code>.env</code> (chmod 600) i restartuje bota uruchomionego z panelu. Panel słucha tylko 127.0.0.1.</div>

    <div class="steps" id="s_steps">
      <div class="step active" data-step="1">1 · Źródła</div>
      <div class="step" data-step="2">2 · Klucze API</div>
      <div class="step" data-step="3">3 · Filtry i limity</div>
      <div class="step" data-step="4">4 · Doradca AI</div>
      <div class="step" data-step="5">5 · Podsumowanie</div>
    </div>

    <div class="setup-step active" data-step="1">
      <div class="field">
        <label for="s_mode">Tryb pracy</label>
        <select id="s_mode">
          <option value="quote">quote - papier + wyceny Jupitera</option>
          <option value="live">live - prawdziwe środki</option>
        </select>
      </div>
      <div class="two">
        <div class="field">
          <label for="s_rpc_mode">RPC Solany</label>
          <select id="s_rpc_mode">
            <option value="public">darmowy publiczny</option>
            <option value="preset">darmowy preset</option>
            <option value="custom">własny URL (z kluczem API)</option>
          </select>
        </div>
        <div class="field" id="s_rpc_preset_wrap" hidden>
          <label for="s_rpc_preset">Darmowy RPC</label>
          <select id="s_rpc_preset">
            <option value="https://api.mainnet-beta.solana.com">Solana mainnet-beta (publiczny)</option>
            <option value="https://rpc.ankr.com/solana">Ankr (darmowy)</option>
            <option value="https://solana-mainnet.public.blastapi.org">Blast (darmowy)</option>
            <option value="https://api.getblock.io">GetBlock (darmowy, wymaga klucza)</option>
          </select>
          <div class="hint">GetBlock wymaga własnego klucza API w polu niżej.</div>
        </div>
        <div class="field" id="s_rpc_url_wrap" hidden>
          <label for="s_rpc_url">URL RPC (z kluczem API)</label>
          <input id="s_rpc_url" autocomplete="off" placeholder="https://eu.fluxrpc.com?key=...">
        </div>
      </div>
      <div class="hint" id="s_rpc_now"></div>
      <div class="two" id="s_paper">
        <div class="field"><label for="s_usd">TRADE_USD / pozycja (papier)</label><input id="s_usd" type="number" min="0.01" step="any"></div>
        <div class="field"><label for="s_demo">Saldo demo (USD)</label><input id="s_demo" type="number" min="0.01" step="any"></div>
      </div>
      <div id="s_live" hidden>
        <div class="two">
          <div class="field"><label for="s_sol">TRADE_SOL / pozycja</label><input id="s_sol" type="number" min="0.000001" step="any"></div>
          <div class="field">
            <label for="s_wallet_kind">Portfel</label>
            <select id="s_wallet_kind">
              <option value="file">plik JSON (zalecane)</option>
              <option value="b58">klucz base58</option>
            </select>
          </div>
        </div>
        <div class="field" id="s_path_wrap"><label for="s_path">Ścieżka pliku klucza</label><input id="s_path" placeholder="~/.config/solana/id.json" autocomplete="off"></div>
        <div class="field" id="s_b58_wrap" hidden><label for="s_b58">Klucz base58</label><input id="s_b58" type="password" autocomplete="off" placeholder="wpisz tylko przy zmianie"></div>
        <div class="hint" id="s_wallet_hint"></div>
        <div class="field"><label for="s_confirm">Potwierdzenie LIVE</label><input id="s_confirm" placeholder="wpisz YES" autocomplete="off"></div>
        <div class="warn">LIVE używa prawdziwych środków. Używaj osobnego portfela z małą kwotą.</div>
      </div>
    </div>

    <div class="setup-step" data-step="2">
      <div class="field"><label for="s_jup">JUPITER_API_KEY (opcjonalny)</label><input id="s_jup" type="password" autocomplete="off" placeholder="puste = bez zmian"></div>
      <div class="field"><label for="s_dexscreener">DEXSCREENER_API_KEY (opcjonalny)</label><input id="s_dexscreener" type="password" autocomplete="off" placeholder="puste = bez zmian"></div>
      <div class="field"><label for="s_rugcheck">RUGCHECK_API_KEY (opcjonalny)</label><input id="s_rugcheck" type="password" autocomplete="off" placeholder="puste = bez zmian"></div>
      <div class="details-block">
        <summary class="hint" style="cursor:pointer">Weryfikacja X (opcjonalna)</summary>
        <label><input id="s_x_required" type="checkbox"> Blokuj wejścia bez poprawnej weryfikacji X</label>
        <div class="field"><label for="s_x_bearer">X API Bearer Token</label><input id="s_x_bearer" type="password" autocomplete="off" placeholder="puste = bez zmian"></div>
        <div class="hint" id="s_x_hint">Weryfikacja ocenia wiek konta, obserwujących i liczbę postów. To nie potwierdza właściciela projektu.</div>
      </div>
    </div>

    <div class="setup-step" data-step="3">
      <div class="details-block">
        <summary class="hint" style="cursor:pointer">Filtry bezpieczeństwa</summary>
        <div class="two">
          <div class="field"><label for="s_min_age">Min. wiek tokena (min)</label><input id="s_min_age" type="number" min="0.5" step="0.5"></div>
          <div class="field"><label for="s_min_liq">Min. płynność (USD)</label><input id="s_min_liq" type="number" min="100" step="100"></div>
        </div>
        <div class="field"><label for="s_scan">Skan nowych pul co (s)</label><input id="s_scan" type="number" min="30" step="30"></div>
        <div class="field"><label for="s_risk">Max mnożnik ryzyka</label><input id="s_risk" type="number" min="1" step="0.1"></div>
        <div class="field"><label for="s_maxpos">Max pozycja (USD, 0=auto)</label><input id="s_maxpos" type="number" min="0" step="1"></div>
        <div class="hint">Niższe wartości = więcej wejść i wyższe ryzyko. Domyślnie: 10 min, 15000 USD, 150 s, mnożnik 2.5.</div>
      </div>
    </div>

    <div class="setup-step" data-step="4">
      <div class="details-block">
        <summary class="hint" style="cursor:pointer">Doradca AI (opcjonalny)</summary>
        <div class="field">
          <label for="s_ai_mode">Tryb AI</label>
          <select id="s_ai_mode">
            <option value="off">wyłączone</option>
            <option value="veto">veto (może zablokować realne wejście)</option>
            <option value="helper">pomocnik (tylko odpowiada na pytania w panelu)</option>
          </select>
        </div>
        <div class="field"><label for="s_ai_url">AI endpoint URL (/chat/completions)</label><input id="s_ai_url" placeholder="https://api.openai.com/v1/chat/completions" autocomplete="off"></div>
        <div class="field"><label for="s_ai_key">Klucz API AI</label><input id="s_ai_key" type="password" autocomplete="off" placeholder="puste = bez zmian"></div>
        <div class="field"><label for="s_ai_model">Model AI</label><input id="s_ai_model" placeholder="gpt-4o-mini" autocomplete="off"></div>
        <div class="hint">Wklej własny endpoint OpenAI-compatible (OpenAI, x.ai, Groq, lokalny model itp.). AI tylko doradza, nigdy nie handluje.</div>
      </div>
    </div>

    <div class="setup-step" data-step="5">
      <div id="s_summary"></div>
    </div>

    <div class="actions" id="s_actions">
      <button id="s_prev" class="ghost">Wstecz</button>
      <button id="s_next">Dalej</button>
      <button id="s_save" class="primary">Zapisz i zastosuj</button>
      <button id="s_close">Anuluj</button>
    </div>
    <div id="s_msg"></div>
  </div>
</div>
<main class="view active" id="view-ov">
  <div class="cards">
    <div class="card"><div class="k">Tryb</div><div class="v" id="c_mode">—</div><div class="s" id="c_mode_s"></div></div>
    <div class="card"><div class="k">Otwarte pozycje</div><div class="v" id="c_open">—</div><div class="s" id="c_open_s"></div></div>
    <div class="card"><div class="k">Najlepsza strategia</div><div class="v" id="c_champ">—</div><div class="s">wybierana po min. 30 transakcjach</div></div>
    <div class="card hero" id="card_wallet"><div class="k">Wolne środki (portfel papierowy)</div><div class="v" id="c_paper">—</div><div class="s" id="c_paper_s"></div>
      <div class="deposit"><input id="dep_usd" type="text" inputmode="decimal" autocomplete="off" placeholder="Kwota w USD" aria-label="Kwota wpłaty w USD"><button class="primary" onclick="deposit()">Wpłać</button></div></div>
    <div class="card"><div class="k">LIVE netto</div><div class="v" id="c_live">—</div><div class="s" id="c_live_s">SOL</div></div>
    <div class="card"><div class="k">Etap LIVE</div><div class="v" id="c_stage">—</div><div class="s" id="c_stage_s"></div><button id="promote_btn" class="primary" style="display:none" onclick="promoteStage()">Potwierdź awans</button></div>
    <div class="card"><div class="k">Shadow: wycena vs papier</div><div class="v" id="c_shadow">—</div><div class="s" id="c_shadow_s"></div></div>
    <div class="card"><div class="k">Portfel</div><div class="v" id="c_wallet">—</div><div class="s" id="c_wallet_s">śledzenie (Stage 10)</div></div>
    <div class="card"><div class="k">Wywiad łańcuchowy</div><div class="v" id="c_onchain">—</div><div class="s" id="c_onchain_s">migawki (Stage 9)</div></div>
    <div class="card"><div class="k">Skaner</div><div class="v" id="c_scan">—</div><div class="s" id="c_scan_s">przepustowość</div></div>
  </div>

  <div class="board">
  <section class="span2">
    <h2>Otwarte pozycje</h2>
    <div class="sc short"><table>
      <thead><tr><th>Ramię</th><th>Token</th><th class="num">Wejście</th>
      <th class="num">Ostatnia</th><th class="num">PnL</th><th class="num">Wiek</th><th>Typ</th></tr></thead>
      <tbody id="positions"></tbody>
    </table></div>
  </section>
  <section>
    <h2>Pamięć – aktywne lekcje</h2>
    <div class="sc short"><table>
      <thead><tr><th>Typ</th><th>Kubełek</th><th class="num">n</th><th class="num">Win</th>
      <th class="num">Śr.</th><th class="num">EMA</th><th class="num">TTL</th></tr></thead>
      <tbody id="memory"></tbody>
    </table></div>
  </section>
  <section class="span2">
      <h2>Ostatnie transakcje (papier)</h2>
      <div class="sc"><table>
        <thead><tr>
          <th><button class="sort-btn" data-sort-table="paper" data-sort-key="ts">Czas <span class="sort-mark">▼</span></button></th>
          <th><button class="sort-btn" data-sort-table="paper" data-sort-key="arm">Ramię <span class="sort-mark">↕</span></button></th>
          <th><button class="sort-btn" data-sort-table="paper" data-sort-key="name">Token <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="paper" data-sort-key="pnl_pct">PnL <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="paper" data-sort-key="pnl_usd">USD <span class="sort-mark">↕</span></button></th>
          <th><button class="sort-btn" data-sort-table="paper" data-sort-key="reason">Powód <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="paper" data-sort-key="hold_min">Czas <span class="sort-mark">↕</span></button></th>
        </tr></thead>
        <tbody id="paper"></tbody>
      </table></div>
    </section>
  <section>
      <h2>Ostatnie transakcje (LIVE)</h2>
      <div class="sc"><table>
        <thead><tr>
          <th><button class="sort-btn" data-sort-table="live" data-sort-key="ts">Czas <span class="sort-mark">▼</span></button></th>
          <th><button class="sort-btn" data-sort-table="live" data-sort-key="arm">Ramię <span class="sort-mark">↕</span></button></th>
          <th><button class="sort-btn" data-sort-table="live" data-sort-key="name">Token <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="live" data-sort-key="sol_in">SOL in <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="live" data-sort-key="sol_out">SOL out <span class="sort-mark">↕</span></button></th>
          <th class="num"><button class="sort-btn" data-sort-table="live" data-sort-key="pnl_sol">PnL <span class="sort-mark">↕</span></button></th>
          <th><button class="sort-btn" data-sort-table="live" data-sort-key="reason">Powód <span class="sort-mark">↕</span></button></th>
        </tr></thead>
        <tbody id="live"></tbody>
      </table></div>
    </section>
  </div>
  <section class="span2" id="position_chart_card" style="margin-top:12px">
    <h2>Wykres pozycji (PAPER)</h2>
    <div class="pad">
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
        <div id="position_chart_status" class="hint" style="flex:1">Kliknij wiersz w Otwarte pozycje lub Ostatnie transakcje (papier).</div>
        <select id="chart_interval" style="background:#0b0d12;color:#e6e9ef;border:1px solid var(--line);border-radius:6px;padding:4px">
          <option value="minute">1m</option>
          <option value="5m">5m</option>
          <option value="15m">15m</option>
          <option value="hour">1h</option>
          <option value="day">1d</option>
        </select>
      </div>
      <svg id="position_chart" viewBox="0 0 800 220" preserveAspectRatio="none"
           style="width:100%;height:220px;background:#0b0d12;border:1px solid var(--line);border-radius:8px"></svg>
      <div id="position_chart_details" class="hint" style="margin-top:6px"></div>
    </div>
  </section>
</main>
<main class="view" id="view-sc">
  <div class="cards">
    <div class="card"><div class="k">Skaner</div><div class="v" id="sc_total">—</div><div class="s" id="sc_total_s">zdarzenia</div></div>
  </div>
  <section>
    <h2>Skaner — kandydaci i powody odrzucenia</h2>
    <div class="pad">
      <div class="actions">
        <button class="pill active" data-stage="all">Wszystkie</button>
        <button class="pill" data-stage="rejected">Odrzucone</button>
        <button class="pill" data-stage="shortlisted">Shortlist</button>
        <button class="pill" data-stage="entered">Wejścia</button>
        <input id="sc_q" type="text" placeholder="szukaj symbol/mint/pool" style="min-width:220px">
        <button id="sc_reload" class="primary">Odśwież</button>
        <button id="sc_more">Załaduj więcej</button>
        <span id="sc_status" class="hint"></span>
      </div>
      <div class="sc"><table>
        <thead><tr>
          <th>Token</th><th class="num">Wiek</th><th class="num">Płynność</th><th class="num">Vol 5m</th>
          <th class="num">Txns</th><th>Bezpieczeństwo</th><th>Status</th><th>Powód</th><th>Ramie</th>
        </tr></thead>
        <tbody id="scanner_rows"></tbody>
      </table></div>
    </div>
  </section>
</main>
<main class="view" id="view-wl">
  <div class="board"><div class="span2"><section>
    <h2>Portfel — śledzone adresy (Stage 10)</h2>
    <div class="pad">
    <div class="field">
      <label for="watch_addresses">Dodaj portfele do obserwowania (po jednym adresie w wierszu; można też wkleić listę rozdzieloną przecinkami)</label>
      <textarea id="watch_addresses" rows="3" placeholder="Adresy publiczne Solana — nigdy nie wklejaj kluczy prywatnych"></textarea>
    </div>
    <div class="actions">
      <select id="watch_label" aria-label="Etykieta portfeli">
        <option value="smart_money">Smart money</option>
        <option value="kol">KOL</option>
        <option value="whale">Whale</option>
      </select>
      <button id="watch_import" class="primary">Importuj do obserwowanych</button>
      <span id="watch_msg" class="hint"></span>
    </div>
    <div class="hint">Import dodaje adresy do lokalnej listy obserwowanych. To nie pobiera ich automatycznie i nie kopiuje transakcji.</div>
    <div class="sc"><table>
      <thead><tr><th>Adres</th><th>Etykieta</th><th>Status</th><th></th></tr></thead>
      <tbody id="watchlist_rows"></tbody>
    </table></div>
    <div id="wallet_card" class="hint">brak skonfigurowanego adresu (ustaw WALLET_ADDRESS w .env)</div>
    <div class="sc"><table id="wallet_table">
      <thead><tr><th>Pole</th><th class="num">Wartość</th></tr></thead>
      <tbody id="wallet_rows"></tbody>
    </table></div>
    <div class="sc"><table id="wallet_holdings">
      <thead><tr><th>Mint</th><th class="num">Ilość</th><th class="num">UI</th></tr></thead>
      <tbody id="wallet_holdings_rows"></tbody>
    </table></div>
  </div>
  </section></div></div>
</main>
<main class="view" id="view-cp">
  <section>
    <h2>Copy trading — sygnały portfeli <span class="badge paper">PAPER / SIMULATION</span></h2>
    <div class="pad hint">Wszystkie sygnały i wyniki są papierowe (PAPER). Brak przycisku live copy.</div>
    <div class="pad" id="copy_status_card">
      <div id="copy_status_line">Status: — | Tryb: PAPER | Live: LIVE_DISABLED</div>
      <div id="copy_metrics_line">Metryki: brak danych</div>
      <button type="button" data-copy-action="pause_module">Wstrzymaj moduł</button>
      <button type="button" data-copy-action="resume_module">Wznów moduł</button>
      <button type="button" data-copy-action="emergency_stop">Stop awaryjny</button>
      <button type="button" data-copy-action="kill_live">Kill switch Live</button>
      <span class="hint">Live nie może być włączony z GUI.</span>
    </div>
    <div class="sc"><table id="copy_signals_table">
      <thead><tr><th>Czas</th><th>Portfel</th><th>Token</th><th>Akcja</th><th>Decyzja</th><th>Powód</th></tr></thead>
      <tbody id="copy_signals_rows"></tbody>
    </table></div>
    <div id="copy_consensus" class="hint"></div>
  </section>
</main>
<main class="view" id="view-sr">
  <div class="board"><div class="span2"><section>
    <h2>Wywiad łańcuchowy (Stage 9)</h2>
    <div class="pad">
    <div id="onchain_card" class="hint">brak danych</div>
    <div class="sc"><table id="onchain_table">
      <thead><tr><th>Metryka</th><th class="num">Wartość</th></tr></thead>
      <tbody id="onchain_rows"></tbody>
    </table></div>
  </div>
  </section></div></div>

  <div class="board"><div class="span2"><section>
    <h2>Inteligencja strategii (Etap C)</h2>
    <div id="si_card" class="hint">brak danych</div>
    <pre id="strategy_intelligence" style="max-height:260px;overflow:auto;font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;word-break:break-word"></pre>
  </section></div></div>
</main>
<main class="view" id="view-lg">
  <div class="board"><div class="span2"><section>
    <h2>Logi bota <span class="dim">(tylko gdy uruchomiony z panelu)</span></h2>
    <pre id="logs" class="pad"></pre>
  </section></div></div>
</main>
<main class="view" id="view-st">
  <div class="actions"><button id="open_setup" class="primary">Otwórz konfigurację</button></div>
  <div class="board"><div class="span2"><section>
    <h2>AI pomocnik</h2>
    <div class="pad">
    <div class="field">
      <label for="ai_system">Instrukcja systemowa (opcjonalna)</label>
      <textarea id="ai_system" rows="3" placeholder="np. Jesteś analitykiem kryptowalut. Odpowiadaj po polsku, zwięźle i konkretnie."></textarea>
    </div>
    <div class="field">
      <label for="ai_question">Twoje pytanie do AI</label>
      <textarea id="ai_question" rows="3" placeholder="Zapytaj o analizę rynku, ryzyko tokena lub strategię..."></textarea>
    </div>
    <div class="actions">
      <button id="ai_ask" class="primary">Zapytaj AI</button>
      <span id="ai_msg" class="hint"></span>
    </div>
    <div id="ai_answer" class="hint"></div>
    <div class="hint">AI odpowiada z Twojego własnego endpointu (ustaw AI_ADVISOR_URL, klucz i model w Konfiguracji). AI tylko doradza, nigdy nie dotyka portfela ani transakcji.</div>
  </div>
  </section></div></div>
</main>
<script>window.__INITIAL__ = __INITIAL_DATA__;</script>
<script>
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const nstr = (x, d) => Number(x).toLocaleString(undefined, {minimumFractionDigits: d, maximumFractionDigits: d});
const price = (x) => !x ? '—' : (x >= 1 ? nstr(x, 4) : Number(x).toPrecision(4));
const cls = (x) => x > 0 ? 'pos' : x < 0 ? 'neg' : '';
const pct = (x) => x === null || x === undefined ? '—' : (x > 0 ? '+' : '') + Number(x).toFixed(2) + '%';
const reasonBadge = (r) => { const t = String(r ?? ''); const k = t === 'target' ? 'g' : t === 'stop' ? 'r' : 'x'; return `<span class="b ${k}">${esc(t)}</span>`; };
const empty = (cols, txt) => `<tr><td colspan="${cols}" class="empty">${txt}</td></tr>`;

let lastLog = null;
let lastState = null;
let scannerStage = 'all';
let scannerQ = '';
let scannerBefore = null;
let scannerEvents = [];
let setupAuto = false;
const tradeSort = {
  paper: {key: 'ts', direction: -1},
  live: {key: 'ts', direction: -1},
};

function setHTML(id, rows) { $(id).innerHTML = rows; }

function sortedTrades(rows, table) {
  const {key, direction} = tradeSort[table];
  return rows.slice().sort((a, b) => {
    if (typeof a[key] === 'number' && typeof b[key] === 'number') {
      return (a[key] - b[key]) * direction;
    }
    return String(a[key] ?? '').localeCompare(String(b[key] ?? ''), undefined,
      {numeric: true, sensitivity: 'base'}) * direction;
  });
}

function chooseTradeSort(table, key) {
  const current = tradeSort[table];
  if (current.key === key) current.direction *= -1;
  else {
    current.key = key;
    current.direction = key === 'ts' ? -1 : 1;
  }
  if (lastState) render(lastState);
}

function updateTradeSortHeaders() {
  document.querySelectorAll('.sort-btn').forEach(button => {
    const current = tradeSort[button.dataset.sortTable];
    const active = current.key === button.dataset.sortKey;
    button.querySelector('.sort-mark').textContent = active
      ? (current.direction < 0 ? '▼' : '▲') : '↕';
    button.setAttribute('aria-label', `${button.dataset.sortKey}, ${active
      ? (current.direction < 0 ? 'descending' : 'ascending') : 'not sorted'}`);
  });
}

let setupStep = 1;

function toggleSetup() {
  const live = $('s_mode').value === 'live';
  const rpcMode = $('s_rpc_mode').value;
  const walletKind = $('s_wallet_kind').value;
  $('s_live').hidden = !live;
  $('s_paper').hidden = live;
  $('s_rpc_preset_wrap').hidden = rpcMode !== 'preset';
  $('s_rpc_url_wrap').hidden = rpcMode !== 'custom';
  $('s_path_wrap').hidden = walletKind !== 'file';
  $('s_b58_wrap').hidden = walletKind !== 'b58';
  updateStepNav();
}

function setStep(n) {
  setupStep = n;
  document.querySelectorAll('.step').forEach(el => {
    el.classList.toggle('active', Number(el.dataset.step) === n);
  });
  document.querySelectorAll('.setup-step').forEach(el => {
    el.classList.toggle('active', Number(el.dataset.step) === n);
  });
  $('s_prev').hidden = n <= 1;
  $('s_next').hidden = n >= 5;
  $('s_save').hidden = n < 5;
  updateStepNav();
  if (n === 5) renderSummary();
}

function prevStep() { if (setupStep > 1) setStep(setupStep - 1); }
function nextStep() { if (setupStep < 5) setStep(setupStep + 1); }

function updateStepNav() {
  const live = $('s_mode').value === 'live';
  if (live && !$('s_confirm').value) {
    $('s_next').disabled = setupStep < 5 ? true : false;
  } else {
    $('s_next').disabled = false;
  }
  $('s_prev').disabled = setupStep <= 1;
}

function fillSetup(s) {
  if (!s) return;
  const c = s.config || {};
  $('s_mode').value = s.mode;
  $('s_rpc_mode').value = c.rpc_mode || 'public';
  $('s_rpc_url').value = '';
  $('s_rpc_preset').value = c.rpc_url || '';
  $('s_rpc_now').textContent = 'obecnie: ' + c.rpc_label +
    (c.rpc_mode === 'custom' ? ' · puste pole zachowuje obecny URL' : '');
  $('s_usd').value = s.trade_usd;
  $('s_demo').value = s.paper.start_usd;
  $('s_sol').value = s.trade_sol;
  $('s_path').value = '';
  $('s_b58').value = '';
  $('s_jup').value = '';
  $('s_dexscreener').value = '';
  $('s_rugcheck').value = '';
  $('s_x_bearer').value = '';
  $('s_x_required').checked = !!c.x_verify_required;
  $('s_x_hint').textContent = c.x_api_configured
    ? 'X API skonfigurowane · puste pole zachowuje token'
    : 'Brak X API tokena · włączony gate będzie odrzucał tokeny';
  $('s_confirm').value = '';
  $('s_min_age').value = c.min_age;
  $('s_min_liq').value = c.min_liq;
  $('s_scan').value = c.scan_sec;
  $('s_risk').value = c.max_risk_mult;
  $('s_maxpos').value = c.max_position_usd;
  $('s_wallet_hint').textContent = 'obecnie: ' + (c.wallet || 'brak portfela') +
    (c.wallet ? ' · puste pole = bez zmian' : ' · live wymaga portfela');
  $('s_ai_mode').value = c.ai_mode || 'off';
  $('s_ai_url').value = c.ai_url || '';
  $('s_ai_key').value = '';
  $('s_ai_model').value = c.ai_model || '';
  $('s_msg').textContent = '';
  $('s_msg').className = '';
  setStep(1);
  toggleSetup();
}

function openSetup() {
  $('setup').hidden = false;
  fillSetup(lastState);
}

function closeSetup() {
  $('setup').hidden = true;
  setupStep = 1;
}

function renderSummary() {
  const lines = [];
  const push = (k, v) => lines.push(`<div><span class="k">${esc(k)}:</span> <span class="v">${esc(v)}</span></div>`);
  push('Tryb', $('s_mode').value);
  const rpcMode = $('s_rpc_mode').value;
  push('RPC', rpcMode === 'public' ? 'darmowy publiczny' : rpcMode === 'preset' ? $('s_rpc_preset').value : $('s_rpc_url').value || 'własny');
  push('TRADE_USD / pozycja', $('s_usd').value || '10');
  push('Saldo demo', $('s_demo').value || '1000');
  if ($('s_mode').value === 'live') {
    push('TRADE_SOL / pozycja', $('s_sol').value || '0.05');
    push('Portfel', $('s_wallet_kind').value === 'file' ? $('s_path').value : 'base58');
  }
  push('Jupiter API', $('s_jup').value ? 'ustawiony' : 'bez zmian');
  push('DexScreener API', $('s_dexscreener').value ? 'ustawiony' : 'bez zmian');
  push('RugCheck API', $('s_rugcheck').value ? 'ustawiony' : 'bez zmian');
  push('Weryfikacja X', $('s_x_required').checked ? 'wł.' : 'wył.');
  push('Min. wiek tokena', $('s_min_age').value || '10 min');
  push('Min. płynność', $('s_min_liq').value || '15000 USD');
  push('Skan co', $('s_scan').value || '150 s');
  push('Max mnożnik ryzyka', $('s_risk').value || '2.0');
  push('Max pozycja', $('s_maxpos').value || 'auto USD');
  push('AI', $('s_ai_mode').value === 'off' ? 'wył.' : $('s_ai_mode').value);
  $('s_summary').innerHTML = lines.join('');
}

async function saveSetup() {
  const kind = $('s_wallet_kind').value;
  const rpcMode = $('s_rpc_mode').value;
  let rpcUrl = '';
  if (rpcMode === 'preset') rpcUrl = $('s_rpc_preset').value;
  else if (rpcMode === 'custom') rpcUrl = $('s_rpc_url').value;

  const payload = {
    mode: $('s_mode').value,
    rpc_mode: rpcMode === 'public' ? 'public' : rpcMode,
    rpc_url: rpcUrl,
    trade_usd: $('s_usd').value || 10,
    trade_sol: $('s_sol').value || '',
    demo_start: $('s_demo').value || 1000,
    wallet_kind: kind,
    wallet: kind === 'file' ? $('s_path').value : $('s_b58').value,
    jupiter: $('s_jup').value,
    dexscreener_api_key: $('s_dexscreener').value,
    rugcheck_api_key: $('s_rugcheck').value,
    x_verify_required: $('s_x_required').checked,
    x_bearer_token: $('s_x_bearer').value,
    confirm: $('s_confirm').value,
    min_age: $('s_min_age').value,
    min_liq: $('s_min_liq').value,
    scan_sec: $('s_scan').value,
    risk_mult: $('s_risk').value,
    max_position: $('s_maxpos').value,
    ai_mode: $('s_ai_mode').value,
    ai_url: $('s_ai_url').value,
    ai_key: $('s_ai_key').value,
    ai_model: $('s_ai_model').value,
  };
  $('s_msg').textContent = 'zapisuję…';
  $('s_msg').className = 'dim';
  try {
    const r = await fetch('/api/setup', {
      method: 'POST',
      headers: {'X-GUI': '1', 'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    const j = await r.json();
    $('s_msg').textContent = j.msg || '';
    $('s_msg').className = j.ok ? 'pos' : 'neg';
    if (j.ok) {
      $('s_b58').value = '';
      $('s_jup').value = '';
      $('s_dexscreener').value = '';
      $('s_rugcheck').value = '';
      $('s_x_bearer').value = '';
      $('s_confirm').value = '';
      refresh();
      setTimeout(closeSetup, 1200);
    }
  } catch (e) {
    $('s_msg').textContent = 'brak połączenia z panelem';
    $('s_msg').className = 'neg';
  }
}

let CUR = localStorage.getItem('cur') || 'SOL';
let FX = {};
function fmtMoney(sol, d = 4, signed = false) {
  if (sol === null || sol === undefined || isNaN(sol)) return '—';
  const rate = CUR === 'USD' ? FX.sol_usd : CUR === 'EUR' ? FX.sol_eur : 1;
  if (!rate) return '—';
  const v = Number(sol) * rate;
  const dd = CUR === 'SOL' ? d : 2;
  return (signed && v >= 0 ? '+' : '') + v.toFixed(dd) + ' ' + CUR;
}
function setCur(c) { CUR = c; localStorage.setItem('cur', c); if (lastState) render(lastState); }
async function promoteStage() {
  const r = await fetch('/api/stage/promote', {method: 'POST', headers: {'X-GUI': '1'}});
  const j = await r.json();
  $('msg').textContent = j.msg || '';
  refresh();
}

function render(s) {
  lastState = s;
  FX = s.fx || {};
  $('cur').value = CUR;
  $('mode').textContent = s.mode.toUpperCase();
  $('mode').className = 'badge ' + s.mode;
  const live = s.status === 'running';
  $('status').textContent = live ? `● działa (PID ${s.pid})`
    : s.status === 'external' ? `● działa poza panelem (PID ${s.ext_pid})` : '○ zatrzymany';
  $('status').className = live ? 'pos' : 'dim';
  $('age').textContent = s.state_age === null ? '' :
    `stan: ${s.state_age < 90 ? s.state_age + ' s' : s.state_age < 5400 ? Math.round(s.state_age / 60) + ' min'
      : s.state_age < 172800 ? (s.state_age / 3600).toFixed(1) + ' h' : (s.state_age / 86400).toFixed(1) + ' d'} temu`;
  $('start').disabled = s.status !== 'stopped';
  $('stop').disabled = s.status !== 'running';

  $('c_mode').textContent = s.mode.toUpperCase();
  $('c_mode_s').textContent = s.mode === 'live' ? `${fmtMoney(s.trade_sol)} / poz.` :
    s.mode === 'quote' ? `papier + wyceny · $${s.trade_usd} / poz.` : `$${s.trade_usd} / poz.`;
  const ai = $('ai_badge');
  if (s.config.ai_configured) {
    ai.textContent = `AI: ${s.config.ai_model || 'model'}`;
    ai.className = 'badge ' + s.config.ai_mode;
    ai.title = `AI ${s.config.ai_mode} · ${s.config.ai_url || 'brak URL'}`;
  } else {
    ai.textContent = 'AI: wyłączone';
    ai.className = 'badge off';
    ai.title = 'Skonfiguruj AI w ustawieniach';
  }
  $('c_open').textContent = s.positions.length;
  const real = s.positions.filter(p => p.real).length;
  $('c_open_s').textContent = real ? `${real} LIVE` : 'tylko papier';
  $('c_champ').textContent = s.champion || 'brak';
  const cash = s.paper.cash_usd;
  $('c_paper').textContent = '$' + nstr(cash, 2);
  $('c_paper').className = 'v ' + (cash <= 0 ? 'neg' : '');
  $('card_wallet').classList.toggle('broke', cash < 1);
  const result = s.paper.n
    ? `Wynik ${s.paper.pnl_usd >= 0 ? '+' : ''}${nstr(s.paper.pnl_usd, 2)}$ z ${s.paper.n} transakcji, ${s.paper.win}% wygranych.`
    : `Start ${nstr(s.paper.start_usd, 0)}$, jeszcze bez transakcji.`;
  const locked = s.paper.open_cost_usd ? ` W otwartych pozycjach: ${nstr(s.paper.open_cost_usd, 2)}$.` : '';
  $('c_paper_s').textContent = result + locked + (cash < 1 ? ' Bot nie otworzy nowych pozycji, dopóki nie wpłacisz pieniędzy.' : '');
  $('c_live').textContent = fmtMoney(s.live_net, 4, true);
  $('c_live_s').textContent = CUR === 'SOL' || !FX.age_sec ? '' :
    `kurs ${Math.round(FX.age_sec / 60)} min temu${FX.stale ? ' · NIEAKTUALNY' : ''}`;
  const st = s.stage || {};
  $('c_stage').textContent = st.enabled ? `Etap ${st.stage}` : 'wyłączona';
  $('c_stage_s').textContent = st.enabled
    ? `${fmtMoney(st.caps.trade_sol)} / poz. · max ${st.caps.max_open} · strata ${fmtMoney(st.caps.loss_sol)} · czyste ${st.clean_streak}/${st.clean_needed}`
    : 'LIVE_STAGE nie ustawione';
  $('promote_btn').style.display = st.enabled && st.promotion_suggested ? '' : 'none';
  const sh = s.shadow || {};
  $('c_shadow').textContent = sh.n ? (sh.share_quote_worse == null ? `${sh.n} wierszy` : `${Math.round(sh.share_quote_worse * 100)}% gorzej`) : '—';
  $('c_shadow_s').textContent = sh.n ? `mediana luki ${sh.median_gap_pct == null ? '—' : sh.median_gap_pct.toFixed(1) + ' pkt'} · brak trasy ${sh.no_route}` : 'brak danych';
  $('c_live').className = 'v ' + cls(s.live_net);
  const wallet = s.wallet || {};
  $('c_wallet').textContent = wallet.available && wallet.balance_native != null
    ? fmtMoney(wallet.balance_native)
    : wallet.available ? 'brak migawki' : '—';
  $('c_wallet_s').textContent = wallet.available
    ? `${wallet.total || 0} migawek · ${wallet.confidence || 'nieznane'}`
    : wallet.address ? 'brak dostępnej migawki' : 'ustaw WALLET_ADDRESS';
  const onchain = s.onchain || {};
  $('c_onchain').textContent = onchain.available
    ? String(onchain.total ?? 0) : '—';
  $('c_onchain_s').textContent = onchain.available
    ? `migawki · wysokie zaufanie ${onchain.high_confidence_count ?? 0}`
    : 'moduł niedostępny';

  const si = s.strategy_intelligence || {};
  const siBox = $('si_card');
  const siPre = $('strategy_intelligence');
  if (siBox) {
    if (!si.available) {
      siBox.textContent = 'moduł inteligencji strategii niedostępny';
      siBox.className = 'hint neg';
      if (siPre) siPre.textContent = '';
    } else {
      siBox.textContent = 'reżim: ' + (si.latest_regime && si.latest_regime.regime ? si.latest_regime.regime : 'brak') +
        ' · kill switch: ' + (si.kill_switch ? 'TAK' : 'nie') +
        ' · manifesty: ' + (si.manifests ? si.manifests.length : 0);
      siBox.className = 'hint pos';
      if (siPre) siPre.textContent = JSON.stringify(si, null, 2);
    }
  }
  const scanner = s.scanner || {};
  const sc = scanner.counters || {};
  $('c_scan').textContent = scanner.available
    ? `${sc.pools_fetched ?? 0}/${sc.evaluated ?? 0}/${sc.rejected ?? 0}/${sc.shortlisted ?? 0}/${sc.entered ?? 0}`
    : '—';
  $('c_scan_s').textContent = scanner.available
    ? `ostatni ${scanner.last_scan_age ?? '?'}s · ${scanner.stale ? 'STALE' : 'ok'}`
    : (scanner.reason || 'moduł niedostępny');
  if ($('sc_total')) {
    $('sc_total').textContent = scanner.available ? (scanner.events_total ?? 0) : '—';
    $('sc_total_s').textContent = scanner.available ? 'zdarzenia' : (scanner.reason || 'brak danych');
  }

  setHTML('positions', s.positions.length ? s.positions.map(p => `<tr class="pos-row" data-mint="${esc(p.mint || '')}" data-pool="${esc(p.pool || '')}" data-entry="${p.entry ?? ''}" data-last="${p.last ?? ''}" data-name="${esc(p.name || '')}" data-trail="${esc(JSON.stringify(p.candles || []))}" style="cursor:pointer">
    <td><span class="b p">${esc(p.arm)}</span></td>
    <td>${esc(p.name)}</td>
    <td class="num">${price(p.entry)}</td>
    <td class="num">${price(p.last)}</td>
    <td class="num ${cls(p.pnl_pct)}">${pct(p.pnl_pct)}</td>
    <td class="num">${p.age_min === null ? '—' : p.age_min.toFixed(0) + ' min'}</td>
    <td>${p.real ? '<span class="neg">LIVE</span>' : '<span class="dim">papier</span>'}</td>
  </tr>`).join('') : empty(7, 'brak otwartych pozycji'));
  document.querySelectorAll('#positions .pos-row').forEach(row => {
    row.onclick = () => loadPositionChart(row);
  });

  const paperTrades = sortedTrades(s.paper.trades, 'paper');
  setHTML('paper', paperTrades.length ? paperTrades.map(t => `<tr class="paper-row" data-trade-id="${esc(t.trade_id ?? '')}" data-mint="${esc(t.mint || '')}" data-pool="${esc(t.pool || '')}" data-entry-ts="${t.entry_ts ?? ''}" data-exit-ts="${t.exit_ts ?? t.ts ?? ''}" data-entry="${t.entry_price ?? ''}" data-exit="${t.exit_price ?? ''}" data-name="${esc(t.name || '')}" data-arm="${esc(t.arm || '')}" data-reason="${esc(t.reason || '')}" data-hold="${t.hold_min ?? ''}" style="cursor:pointer">
    <td>${esc(t.time)}</td>
    <td><span class="b p">${esc(t.arm)}</span></td>
    <td>${esc(t.name)}</td>
    <td class="num ${cls(t.pnl_pct)}">${pct(t.pnl_pct)}</td>
    <td class="num ${cls(t.pnl_usd)}">${t.pnl_usd >= 0 ? '+' : ''}${nstr(t.pnl_usd, 2)}$</td>
    <td>${reasonBadge(t.reason)}</td>
    <td class="num">${(t.hold_min === null || t.hold_min === undefined || isNaN(t.hold_min)) ? "-" : Number(t.hold_min).toFixed(0) + " min"}</td>
  </tr>`).join('') : empty(7, 'brak zamkniętych transakcji'));

  document.querySelectorAll('#paper .paper-row').forEach(row => {
    row.onclick = () => {
      document.querySelectorAll('#paper .paper-row').forEach(r => r.classList.remove('selected'));
      row.classList.add('selected');
      loadTradeChart(row.dataset.tradeId, $('chart_interval') ? $('chart_interval').value : 'minute');
    };
  });

  const liveTrades = sortedTrades(s.live.trades, 'live');
  setHTML('live', liveTrades.length ? liveTrades.map(t => `<tr>
    <td>${esc(t.time)}</td>
    <td><span class="b p">${esc(t.arm)}</span></td>
    <td>${esc(t.name)}</td>
    <td class="num">${fmtMoney(t.sol_in)}</td>
    <td class="num">${fmtMoney(t.sol_out)}</td>
    <td class="num ${cls(t.pnl_sol)}">${fmtMoney(t.pnl_sol, 4, true)}</td>
    <td>${reasonBadge(t.reason)}</td>
  </tr>`).join('') : empty(7, 'brak transakcji LIVE'));

  setHTML('memory', s.memory.length ? s.memory.map(m => `<tr>
    <td class="${m.kind === 'warn' ? 'neg' : 'pos'}">${m.kind.toUpperCase()}${m.shock ? ' (szok)' : ''}</td>
    <td>${esc(m.key)}</td>
    <td class="num">${m.n}</td>
    <td class="num">${m.win.toFixed(0)}%</td>
    <td class="num ${cls(m.avg)}">${m.avg > 0 ? '+' : ''}${m.avg.toFixed(1)}%</td>
    <td class="num ${cls(m.ema)}">${m.ema === null ? '—' : m.ema.toFixed(0) + '%'}</td>
    <td class="num">${m.ttl_d === null ? '—' : m.ttl_d.toFixed(0) + ' d'}</td>
  </tr>`).join('') : empty(7, 'brak aktywnych lekcji'));

  // --- portfel (Stage 10) ---
  const watchlist = s.watched_wallets || {};
  const watchRows = watchlist.wallets || [];
  $('watchlist_rows').innerHTML = watchRows.length ? watchRows.map(w => `<tr>
    <td class="mono">${esc(w.address)}</td>
    <td>${esc(w.label)}</td>
    <td>${w.enabled ? 'aktywny' : 'wyłączony'}</td>
    <td><button class="watch-remove" data-address="${esc(w.address)}">Usuń</button></td>
  </tr>`).join('') : empty(4, watchlist.available
    ? 'brak obserwowanych portfeli' : 'lista portfeli niedostępna');
  document.querySelectorAll('.watch-remove').forEach(button => {
    button.onclick = () => manageWatchlist({
      action: 'remove', address: button.dataset.address
    });
  });

  // --- copy trading (paper) ---
  const copy = s.copy_trading || {};
  const copyRows = copy.signals || [];
  if ($('copy_signals_rows')) {
    $('copy_signals_rows').innerHTML = copyRows.length ? copyRows.map(sig => `<tr>
      <td>${esc(sig.ts ? new Date(sig.ts * 1000).toLocaleTimeString() : '—')}</td>
      <td class="mono">${esc((sig.address || '').slice(0, 8))}</td>
      <td class="mono">${esc(sig.token || '—')}</td>
      <td>${esc(sig.action || '—')}</td>
      <td>${esc(sig.decision || 'advisory')}</td>
      <td>${esc(sig.reason || sig.copy_result || '—')}</td>
    </tr>`).join('') : empty(6, copy.available ? 'Brak sygnałów (PAPER)' : 'Dane copy trading niedostępne');
  }
  if ($('copy_consensus')) {
    const c = copy.consensus || [];
    $('copy_consensus').textContent = c.length
      ? 'Konsensus: ' + c.map(x => `${x.token} (${x.count} portfeli)`).join(', ')
      : 'Brak konsensusu';
  }
  if ($('copy_status_line')) {
    const st = copy.module_status || {};
    $('copy_status_line').textContent =
      `Status: ${esc(st.status || 'DEGRADED')} | Tryb: ${esc(copy.mode || 'PAPER')} `
      + `| Live: ${esc(copy.live_status || 'LIVE_DISABLED')}`
      + (copy.last_event_lag_sec == null ? '' : ` | opóźnienie: ${Number(copy.last_event_lag_sec).toFixed(1)}s`);
  }
  if ($('copy_metrics_line')) {
    const m = copy.metrics || {};
    $('copy_metrics_line').textContent = 'Zdarzenia: '
      + (m.observed_events == null ? '—' : m.observed_events)
      + ' | Decyzje: ' + Object.values(m.decisions || {}).reduce((a, b) => a + b, 0)
      + ' | PnL PAPER: ' + ((copy.paper_positions || {}).summary
        && copy.paper_positions.summary.realized_net_pnl_sol != null
        ? Number(copy.paper_positions.summary.realized_net_pnl_sol).toFixed(6) : '—');
  }
  document.querySelectorAll('[data-copy-action]').forEach(button => {
    button.onclick = () => copyControl(button.dataset.copyAction);
  });

  const w = s.wallet || {};
  const walletBox = $('wallet_card');
  const walletRows = $('wallet_rows');
  const walletHoldings = $('wallet_holdings');
  const walletHoldingsRows = $('wallet_holdings_rows');
  if (!w.available) {
    walletBox.textContent = w.address
      ? 'brak skonfigurowanego adresu portfela (WALLET_ADDRESS w .env)'
      : 'moduł portfela niedostępny';
    walletBox.className = 'hint neg';
    walletRows.innerHTML = empty(2, '—');
    walletHoldings.hidden = true;
  } else {
    walletBox.textContent = `portfel ${esc(w.address)} · zaufanie ${w.confidence || '—'}`;
    walletBox.className = 'hint pos';
    walletHoldings.hidden = false;
    const rows = [
      ['Saldo natywne (SOL)', w.balance_native === null || w.balance_native === undefined ? '—' : Number(w.balance_native).toFixed(4)],
      ['Saldo (USD)', w.balance_usd === null || w.balance_usd === undefined ? '—' : '$' + nstr(w.balance_usd, 2)],
      ['Liczba pozycji', w.holding_count === null || w.holding_count === undefined ? '—' : w.holding_count],
      ['PnL 24h (USD)', w.pnl_24h_usd === null || w.pnl_24h_usd === undefined ? '—' : (w.pnl_24h_usd >= 0 ? '+' : '') + nstr(w.pnl_24h_usd, 2)],
      ['Win rate', w.win_rate === null || w.win_rate === undefined ? '—' : Number(w.win_rate).toFixed(0) + '%'],
      ['Transakcje 24h', w.tx_count_24h === null || w.tx_count_24h === undefined ? '—' : w.tx_count_24h],
      ['Łącznie migawek', w.total === null || w.total === undefined ? '—' : w.total],
    ];
    walletRows.innerHTML = rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${esc(v)}</td></tr>`).join('');
    const holdings = w.holdings || [];
    walletHoldingsRows.innerHTML = holdings.length ? holdings.map(h => `<tr>
      <td>${esc(h.mint)}</td>
      <td class="num">${esc(h.amount)}</td>
      <td class="num">${esc(h.ui_amount)}</td>
    </tr>`).join('') : empty(3, 'brak pozycji');
  }

  // --- wywiad łańcuchowy (Stage 9) ---
  const o = s.onchain || {};
  const onchainBox = $('onchain_card');
  const onchainRows = $('onchain_rows');
  if (!o.available) {
    onchainBox.textContent = 'moduł wywiadu łańcuchowego niedostępny';
    onchainBox.className = 'hint neg';
    onchainRows.innerHTML = empty(2, '—');
  } else {
    onchainBox.textContent = `migawek: ${o.total === undefined ? '—' : o.total} · zaufanie wysokie: ${o.high_confidence_count === undefined ? '—' : o.high_confidence_count}`;
    onchainBox.className = 'hint pos';
    const orows = [
      ['Łącznie migawek', o.total === undefined ? '—' : o.total],
      ['Zaufanie wysokie', o.high_confidence_count === undefined ? '—' : o.high_confidence_count],
      ['Zaufanie średnie', o.medium_confidence_count === undefined ? '—' : o.medium_confidence_count],
      ['Zaufanie niskie', o.low_confidence_count === undefined ? '—' : o.low_confidence_count],
      ['Zaufanie nieznane', o.unknown_confidence_count === undefined ? '—' : o.unknown_confidence_count],
    ];
    onchainRows.innerHTML = orows.map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${esc(v)}</td></tr>`).join('');
  }

  // strategy intelligence rendered above

  const logs = s.logs.join("\n");
  if (logs !== lastLog) {
    const box = $('logs');
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.textContent = logs || 'brak logów';
    if (atBottom) box.scrollTop = box.scrollHeight;
    lastLog = logs;
  }

  if (!s.configured && !setupAuto) {
    setupAuto = true;
    openSetup();
  }
  updateTradeSortHeaders();
}

let refreshing = false, lastCopy = null;
async function refresh() {
  if (refreshing) return;                    // wolna sieć: nie kolejkujemy zapytań co 3 s
  refreshing = true;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 20000);
  try {
    // Dane Copy Trading są ciężkie (setki kB): dociągamy je tylko, gdy ta karta jest otwarta.
    const copy = $('view-cp') && $('view-cp').classList.contains('active') ? '?copy=1' : '';
    const r = await fetch('/api/state' + copy, {cache: 'no-store', signal: ctl.signal});
    if (!r.ok) throw new Error();
    const j = await r.json();
    if (j.copy_trading) lastCopy = j.copy_trading; else if (lastCopy) j.copy_trading = lastCopy;
    render(j);
  } catch (e) {
    $('status').textContent = '● brak połączenia z panelem';
    $('status').className = 'neg';
  } finally {
    clearTimeout(timer);
    refreshing = false;
  }
}

async function action(route) {
  $('msg').textContent = '…';
  try {
    const r = await fetch(route, {method: 'POST', headers: {'X-GUI': '1'}});
    const j = await r.json();
    $('msg').textContent = j.msg || (j.ok ? 'ok' : 'błąd');
  } catch (e) {
    $('msg').textContent = 'brak połączenia';
  }
  setTimeout(() => { $('msg').textContent = ''; }, 5000);
  refresh();
}

// Pole wpłaty przyjmuje tylko cyfry i jedną kropkę: bez minusa, liter i notacji "e".
$('dep_usd').oninput = function () {
  if (/[^0-9.,]/.test(this.value)) {
    $('msg').textContent = 'tylko cyfry (bez minusa i liter)';
    setTimeout(() => { $('msg').textContent = ''; }, 3000);
  }
  let v = this.value.replace(',', '.').replace(/[^0-9.]/g, '');
  const i = v.indexOf('.');
  if (i >= 0) v = v.slice(0, i + 1) + v.slice(i + 1).replace(/\./g, '');
  this.value = v;
};

async function deposit() {
  const usd = Number($('dep_usd').value);
  if (!(usd > 0)) {
    $('msg').textContent = 'wpisz kwotę większą od zera';
    setTimeout(() => { $('msg').textContent = ''; }, 5000);
    return;
  }
  try {
    const r = await fetch('/api/deposit', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-GUI': '1'},
      body: JSON.stringify({usd}),
    });
    const j = await r.json();
    $('msg').textContent = j.msg || (j.ok ? 'ok' : 'błąd');
    if (j.ok) $('dep_usd').value = '';
  } catch (e) {
    $('msg').textContent = 'brak połączenia';
  }
  setTimeout(() => { $('msg').textContent = ''; }, 5000);
  refresh();
}

async function copyControl(action) {
  const line = $('copy_status_line');
  if (line) line.textContent = 'Wysyłanie: ' + action;
  try {
    const response = await fetch('/api/copy_controls', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-GUI': '1'},
      body: JSON.stringify({action}),
    });
    const result = await response.json();
    if (line) line.textContent = result.ok ? ('ok: ' + action) : ('błąd: ' + (result.msg || action));
    if (result.ok) refresh();
  } catch (e) {
    if (line) line.textContent = 'brak połączenia';
  }
}

async function manageWatchlist(payload) {
  const msg = $('watch_msg');
  msg.textContent = '…';
  try {
    const response = await fetch('/api/watchlist', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-GUI': '1'},
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    msg.textContent = result.msg || (result.ok ? 'ok' : 'błąd');
    msg.className = 'hint ' + (result.ok ? 'pos' : 'neg');
    if (result.ok) {
      $('watch_addresses').value = '';
      refresh();
    }
  } catch (e) {
    msg.textContent = 'brak połączenia';
    msg.className = 'hint neg';
  }
}

$('watch_import').onclick = () => manageWatchlist({
  action: 'import',
  addresses: $('watch_addresses').value,
  label: $('watch_label').value,
});
$('start').onclick = () => action('/api/start');
$('stop').onclick = () => action('/api/stop');

async function adminCall(route, body) {
  const opt = body === undefined ? {} : {method: 'POST', headers: {'X-GUI': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const r = await fetch(route, opt);
  const j = await r.json().catch(() => ({ok: false, msg: 'zła odpowiedź'}));
  if (!j.ok) throw new Error(j.msg || ('błąd ' + r.status));
  return j;
}
const adminTime = (t) => t ? new Date(t * 1000).toLocaleString() : '';
function adminMsg(t, bad) { const m = $('a_msg'); m.textContent = t; m.style.color = bad ? 'var(--bad, #e66)' : ''; }
async function adminLoad() {
  try {
    const [st, nt, bk] = await Promise.all([adminCall('/api/admin/settings'), adminCall('/api/admin/notifications'), adminCall('/api/admin/backups')]);
    $('a_settings').innerHTML = Object.entries(st.settings).filter(([k]) => k !== 'NTFY_MUTE').map(([k, v]) =>
      `<div class="field"><label>${esc(k)}${v.restart_required ? ' (restart)' : ''}</label>` +
      `<input data-key="${esc(k)}" value="${esc(v.value ?? '')}" placeholder="z .env / domyślne"></div>`).join('') +
      '<div class="actions"><button id="a_save">Zapisz ustawienia</button></div>';
    $('a_save').onclick = adminSave;
    const ns = nt.status || {};
    $('a_ntfy_cfg').textContent = (ns.enabled ? 'włączone' : 'wyłączone') + ' · serwer: ' + (ns.url || 'brak (NTFY_URL w środowisku)') + ' · temat: ' + (ns.topic || 'brak');
    $('a_ntfy_events').innerHTML = (ns.events || []).map(e =>
      `<label class="chk"><input type="checkbox" data-ev="${esc(e.name)}" ${(ns.muted || []).includes(e.name) ? '' : 'checked'}> ${esc(e.name)}${e.critical ? ' (krytyczne)' : ''}</label>`).join(' ') +
      ((ns.events || []).length ? ' <button id="a_ev_save">Zapisz zdarzenia</button>' : '');
    if ($('a_ev_save')) $('a_ev_save').onclick = async () => {
      const muted = [...document.querySelectorAll('#a_ntfy_events input[data-ev]')].filter(i => !i.checked).map(i => i.dataset.ev).join(',');
      try { await adminCall('/api/admin/settings', {changes: {NTFY_MUTE: muted}}); adminMsg('Zdarzenia zapisane'); adminLoad(); } catch (e) { adminMsg(e.message, true); }
    };
    $('a_ntfy').textContent = (nt.history || []).slice(0, 5).map(h => `${adminTime(h.created_at)} ${h.event} ${h.status}`).join('\n') || 'brak historii';
    $('a_backups').textContent = (bk.backups || []).slice(0, 5).map(b => `${adminTime(b.created)} ${b.name}`).join('\n') || 'brak kopii';
  } catch (e) { adminMsg(e.message, true); }
}
async function adminSave() {
  const changes = {};
  document.querySelectorAll('#a_settings input[data-key]').forEach(i => { if (i.value !== '') changes[i.dataset.key] = i.value; });
  try {
    const j = await adminCall('/api/admin/settings', {changes});
    adminMsg('Zapisano' + (j.restart_required.length ? '; restart bota wymagany dla: ' + j.restart_required.join(', ') : ''));
    adminLoad();
  } catch (e) { adminMsg(e.message, true); }
}
async function adminReset(apply) {
  try {
    const j = await adminCall('/api/admin/reset/' + $('a_scope').value, {apply, confirm: $('a_confirm').value});
    $('a_reset').textContent = JSON.stringify(j, null, 1);
    adminMsg(apply ? 'Reset wykonany' : 'Podgląd: nic nie zmieniono');
  } catch (e) { adminMsg(e.message, true); }
}
$('admin_open').onclick = () => { $('admin').hidden = false; adminLoad(); };
$('a_close').onclick = () => { $('admin').hidden = true; };
$('a_preview').onclick = () => adminReset(false);
$('a_apply').onclick = () => { if (confirm('Wykonać reset? Tego nie da się cofnąć poza kopią zapasową.')) adminReset(true); };
$('a_backup').onclick = async () => { try { await adminCall('/api/admin/backups', {}); adminMsg('Kopia uruchomiona w tle'); } catch (e) { adminMsg(e.message, true); } };
$('a_ntfy_test').onclick = async () => { try { await adminCall('/api/admin/notifications/test', {}); adminMsg('Test wysłany'); adminLoad(); } catch (e) { adminMsg(e.message, true); } };
$('config').onclick = openSetup;
$('s_close').onclick = closeSetup;
$('s_save').onclick = () => saveSetup();
$('s_prev').onclick = prevStep;
$('s_next').onclick = nextStep;
$('s_mode').onchange = toggleSetup;
$('s_rpc_mode').onchange = toggleSetup;
$('s_wallet_kind').onchange = toggleSetup;
$('s_confirm').oninput = updateStepNav;
$('ai_ask').onclick = askAI;

async function askAI() {
  const msg = $('ai_msg');
  const answer = $('ai_answer');
  msg.textContent = '…';
  answer.textContent = '';
  answer.className = 'hint';
  try {
    const response = await fetch('/api/ai_ask', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-GUI': '1'},
      body: JSON.stringify({
        question: $('ai_question').value,
        system: $('ai_system').value,
      }),
    });
    const result = await response.json();
    msg.textContent = result.msg || (result.ok ? 'ok' : 'błąd');
    msg.className = 'hint ' + (result.ok ? 'pos' : 'neg');
    if (result.ok) {
      answer.textContent = result.answer || '(pusta odpowiedź)';
      answer.className = 'hint pos';
    }
  } catch (e) {
    msg.textContent = 'brak połączenia';
    msg.className = 'hint neg';
  }
}
document.querySelectorAll('.sort-btn').forEach(button => {
  button.onclick = () => chooseTradeSort(button.dataset.sortTable, button.dataset.sortKey);
});
const globalSearch = $('global_search');
if (globalSearch) {
  globalSearch.addEventListener('input', () => {
    const q = globalSearch.value.trim().toLowerCase();
    document.querySelectorAll('tbody tr').forEach(row => {
      row.style.display = (!q || row.textContent.toLowerCase().includes(q)) ? '' : 'none';
    });
  });
}

document.querySelectorAll('#view-sc .pill').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('#view-sc .pill').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    scannerStage = btn.dataset.stage || 'all';
    loadScanner(true);
  };
});
const scReload = $('sc_reload');
if (scReload) scReload.onclick = () => loadScanner(true);
const scMore = $('sc_more');
if (scMore) scMore.onclick = () => loadScanner(false);
const chartIv = $('chart_interval');
if (chartIv) chartIv.addEventListener('change', () => { if (currentTradeChartId) loadTradeChart(currentTradeChartId, chartIv.value); });
const scQ = $('sc_q');
if (scQ) scQ.addEventListener('change', () => { scannerQ = scQ.value.trim(); loadScanner(true); });


async function loadPositionChart(row) {
  const mint = row.dataset.mint || '';
  const pool = row.dataset.pool || '';
  const entry = Number(row.dataset.entry || 0);
  const last = Number(row.dataset.last || 0);
  const name = row.dataset.name || '';
  const status = $('position_chart_status');
  const svg = $('position_chart');
  if (!svg) return;
  status.textContent = `Ładowanie wykresu: ${name}…`;
  status.className = 'hint';
  svg.innerHTML = '';
  const params = new URLSearchParams();
  if (mint) params.set('mint', mint);
  if (pool) params.set('pool', pool);
  let j = null, why = '';
  try {
    j = await (await fetch('/api/ohlcv?' + params.toString(), {cache: 'no-store'})).json();
    if (!j || j.error || !(j.candles || []).length) { why = (j && j.error) || 'brak świec'; j = null; }
  } catch (e) {
    why = 'brak połączenia';
  }
  if (j) {
    renderPositionChart(svg, j.candles, entry, last, name);
    status.textContent = `${name} · ${j.candles.length} świec${j.stale ? ' (stale)' : ''}`;
    status.className = 'hint ' + (j.stale ? 'dim' : 'pos');
    return;
  }
  // GeckoTerminal niedostępny (np. 429): rysujemy z własnych cen bota.
  let own = [];
  try { own = JSON.parse(row.dataset.trail || '[]'); } catch (e) {}
  if (own.length) {
    renderPositionChart(svg, own, entry, last, name);
    status.textContent = `${name} · ${own.length} świec z cen bota (GeckoTerminal: ${why})`;
    status.className = 'hint dim';
    return;
  }
  status.textContent = `Wykres niedostępny: ${why}`;
  status.className = 'hint neg';
  svg.innerHTML = `<text x="10" y="20" fill="#8b93a5" font-size="12">unavailable</text>`;
}

function renderPositionChart(svg, candles, entry, last, name) {
  const w = Math.max(320, svg.clientWidth || 800);
  const h = 220;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  svg.innerHTML = '';
  const margin = {left: 8, right: 8, top: 12, bottom: 18};
  const plotW = w - margin.left - margin.right;
  const plotH = h - margin.top - margin.bottom;
  const times = candles.map(c => c[0]);
  const tMin = times[0];
  const tMax = times[times.length - 1];
  const lows = candles.map(c => c[3]);
  const highs = candles.map(c => c[2]);
  let minP = Math.min(...lows);
  let maxP = Math.max(...highs);
  if (entry > 0) { minP = Math.min(minP, entry); maxP = Math.max(maxP, entry); }
  if (last > 0) { minP = Math.min(minP, last); maxP = Math.max(maxP, last); }
  const pad = (maxP - minP) * 0.08 || Math.max(Math.abs(maxP) * 0.01, 1e-12);
  minP -= pad; maxP += pad;
  const xFor = (t) => tMax === tMin ? margin.left + plotW / 2 : margin.left + (t - tMin) / (tMax - tMin) * plotW;
  const yFor = (p) => margin.top + (maxP - p) / (maxP - minP) * plotH;
  if (entry > 0) {
    const y = yFor(entry);
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('x1', margin.left); line.setAttribute('x2', w - margin.right);
    line.setAttribute('y1', y); line.setAttribute('y2', y);
    line.setAttribute('stroke', '#5b8cff'); line.setAttribute('stroke-dasharray', '4 4');
    svg.appendChild(line);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', margin.left + 2); t.setAttribute('y', y - 3);
    t.setAttribute('fill', '#93b4ff'); t.setAttribute('font-size', '10');
    t.textContent = 'entry ' + entry.toPrecision(4);
    svg.appendChild(t);
  }
  for (let i = 0; i < candles.length; i++) {
    const c = candles[i];
    const t = c[0], o = c[1], h = c[2], l = c[3], cl = c[4];
    const x = xFor(t);
    const nextT = i + 1 < candles.length ? candles[i + 1][0] : t + 60;
    const halfW = Math.max(1, Math.min(6, (xFor(nextT) - x) * 0.35));
    const wick = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    wick.setAttribute('x1', x); wick.setAttribute('x2', x);
    wick.setAttribute('y1', yFor(h)); wick.setAttribute('y2', yFor(l));
    wick.setAttribute('stroke', cl >= o ? '#4ade80' : '#f87171');
    svg.appendChild(wick);
    const body = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    const top = yFor(Math.max(o, cl));
    const bottom = yFor(Math.min(o, cl));
    body.setAttribute('x', x - halfW);
    body.setAttribute('y', top);
    body.setAttribute('width', halfW * 2);
    body.setAttribute('height', Math.max(1, bottom - top));
    body.setAttribute('fill', cl >= o ? '#4ade80' : '#f87171');
    body.setAttribute('opacity', '0.85');
    svg.appendChild(body);
  }
  if (last > 0) {
    const lastCandle = candles[candles.length - 1];
    const x = xFor(lastCandle[0]);
    const y = yFor(last);
    const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    circle.setAttribute('cx', x); circle.setAttribute('cy', y); circle.setAttribute('r', 4);
    circle.setAttribute('fill', '#e6e9ef');
    svg.appendChild(circle);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', x + 6); t.setAttribute('y', y + 4);
    t.setAttribute('fill', '#e6e9ef'); t.setAttribute('font-size', '10');
    t.textContent = 'last ' + last.toPrecision(4);
    svg.appendChild(t);
  }
}

let currentTradeChartId = null;
async function loadTradeChart(tradeId, interval) {
  if (!tradeId) return;
  currentTradeChartId = tradeId;
  const iv = interval || ($('chart_interval') ? $('chart_interval').value : 'minute');
  const status = $('position_chart_status');
  const svg = $('position_chart');
  const details = $('position_chart_details');
  if (!svg) return;
  status.textContent = 'Ladowanie wykresu transakcji...';
  status.className = 'hint';
  svg.innerHTML = '';
  if (details) details.textContent = '';
  const params = new URLSearchParams();
  params.set('trade_id', tradeId);
  params.set('mode', 'paper');
  params.set('interval', iv);
  try {
    const r = await fetch('/api/trade-chart?' + params.toString(), {cache: 'no-store'});
    const j = await r.json();
    if (!j || j.available === false || (j.chart && j.chart.error)) {
      const err = (j && j.chart && j.chart.error) ? j.chart.error : (j && j.msg ? j.msg : 'blad');
      status.textContent = 'Wykres niedostepny: ' + err;
      status.className = 'hint neg';
      svg.innerHTML = '<text x="10" y="20" fill="#8b93a5" font-size="12">unavailable</text>';
      return;
    }
    const candles = (j.chart && j.chart.candles) ? j.chart.candles : [];
    if (!candles.length) {
      status.textContent = 'Wykres niedostepny: brak swiec.';
      status.className = 'hint neg';
      svg.innerHTML = '<text x="10" y="20" fill="#8b93a5" font-size="12">unavailable</text>';
      if (details) details.textContent = 'Brak danych historycznych dla tego zakresu.';
      return;
    }
    renderTradeChart(svg, candles, j);
    const t = j.trade || {};
    status.textContent = (t.name || '') + ' - ' + candles.length + ' swiec' + (j.chart.stale ? ' (stale)' : '') + (j.chart.source === 'bot' ? ' (ceny bota, GeckoTerminal niedostepny)' : '');
    status.className = 'hint ' + (j.chart.stale ? 'dim' : 'pos');
    if (details) {
      const parts = [];
      if (t.arm) parts.push('strategia: ' + t.arm);
      if (t.entry_time) parts.push('wejscie: ' + new Date(t.entry_time * 1000).toLocaleString());
      if (t.exit_time) parts.push('wyjscie: ' + new Date(t.exit_time * 1000).toLocaleString());
      if (t.entry_price != null) parts.push('cena wejscia: ' + Number(t.entry_price).toPrecision(4));
      if (t.exit_price != null) parts.push('cena wyjscia: ' + Number(t.exit_price).toPrecision(4));
      if (t.quantity != null) parts.push('ilosc: ' + Number(t.quantity).toPrecision(4));
      if (t.size_usd != null) parts.push('USD: ' + Number(t.size_usd).toFixed(2));
      if (t.realized_pnl != null) parts.push('PnL: ' + Number(t.realized_pnl).toFixed(4) + ' USD (' + Number(t.realized_pnl_pct).toFixed(2) + '%)');
      if (t.reason) parts.push('powod: ' + t.reason);
      if (t.hold_min != null) parts.push('czas: ' + Number(t.hold_min).toFixed(0) + ' min');
      details.textContent = parts.join(' | ');
    }
  } catch (e) {
    status.textContent = 'Wykres niedostepny: brak polaczenia.';
    status.className = 'hint neg';
    svg.innerHTML = '<text x="10" y="20" fill="#8b93a5" font-size="12">unavailable</text>';
  }
}

function renderTradeChart(svg, candles, payload) {
  const w = Math.max(320, svg.clientWidth || 800);
  const h = 220;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  svg.innerHTML = '';
  const margin = {left: 8, right: 8, top: 12, bottom: 18};
  const plotW = w - margin.left - margin.right;
  const plotH = h - margin.top - margin.bottom;
  const trade = payload.trade || {};
  const entryPrice = Number(trade.entry_price || payload.entry_marker && payload.entry_marker.price || 0);
  const exitPrice = Number(trade.exit_price || payload.exit_marker && payload.exit_marker.price || 0);
  const entryTs = Number(trade.entry_time || (payload.entry_marker && payload.entry_marker.ts) || 0);
  const exitTs = Number(trade.exit_time || (payload.exit_marker && payload.exit_marker.ts) || 0);

  const times = candles.map(c => c[0]);
  let tMin = times.length ? times[0] : entryTs;
  let tMax = times.length ? times[times.length-1] : exitTs;
  if (entryTs > 0) { tMin = Math.min(tMin, entryTs); tMax = Math.max(tMax, entryTs); }
  if (exitTs > 0) { tMin = Math.min(tMin, exitTs); tMax = Math.max(tMax, exitTs); }

  const lows = candles.map(c => c[3]);
  const highs = candles.map(c => c[2]);
  let minP = lows.length ? Math.min(...lows) : entryPrice;
  let maxP = highs.length ? Math.max(...highs) : entryPrice;
  if (entryPrice > 0) { minP = Math.min(minP, entryPrice); maxP = Math.max(maxP, entryPrice); }
  if (exitPrice > 0) { minP = Math.min(minP, exitPrice); maxP = Math.max(maxP, exitPrice); }
  const pad = (maxP - minP) * 0.08 || Math.max(Math.abs(maxP) * 0.01, 1e-12);
  minP -= pad; maxP += pad;

  const xFor = (t) => tMax === tMin ? margin.left + plotW / 2 : margin.left + (t - tMin) / (tMax - tMin) * plotW;
  const yFor = (p) => margin.top + (maxP - p) / (maxP - minP) * plotH;

  if (entryPrice > 0) {
    const y = yFor(entryPrice);
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('x1', margin.left); line.setAttribute('x2', w - margin.right);
    line.setAttribute('y1', y); line.setAttribute('y2', y);
    line.setAttribute('stroke', '#5b8cff'); line.setAttribute('stroke-dasharray', '4 4');
    svg.appendChild(line);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', margin.left + 2); t.setAttribute('y', y - 3);
    t.setAttribute('fill', '#93b4ff'); t.setAttribute('font-size', '10');
    t.textContent = 'BUY ' + entryPrice.toPrecision(4);
    svg.appendChild(t);
  }
  if (exitPrice > 0) {
    const y = yFor(exitPrice);
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('x1', margin.left); line.setAttribute('x2', w - margin.right);
    line.setAttribute('y1', y); line.setAttribute('y2', y);
    line.setAttribute('stroke', '#f59e0b'); line.setAttribute('stroke-dasharray', '4 4');
    svg.appendChild(line);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', margin.left + 2); t.setAttribute('y', y + 12);
    t.setAttribute('fill', '#fbbf24'); t.setAttribute('font-size', '10');
    t.textContent = 'SELL ' + exitPrice.toPrecision(4);
    svg.appendChild(t);
  }

  for (let i = 0; i < candles.length; i++) {
    const c = candles[i];
    const t = c[0], o = c[1], h = c[2], l = c[3], cl = c[4];
    const x = xFor(t);
    const nextT = i + 1 < candles.length ? candles[i + 1][0] : t + 60;
    const halfW = Math.max(1, Math.min(6, (xFor(nextT) - x) * 0.35));
    const wick = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    wick.setAttribute('x1', x); wick.setAttribute('x2', x);
    wick.setAttribute('y1', yFor(h)); wick.setAttribute('y2', yFor(l));
    wick.setAttribute('stroke', cl >= o ? '#4ade80' : '#f87171');
    svg.appendChild(wick);
    const body = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    const top = yFor(Math.max(o, cl));
    const bottom = yFor(Math.min(o, cl));
    body.setAttribute('x', x - halfW);
    body.setAttribute('y', top);
    body.setAttribute('width', halfW * 2);
    body.setAttribute('height', Math.max(1, bottom - top));
    body.setAttribute('fill', cl >= o ? '#4ade80' : '#f87171');
    body.setAttribute('opacity', '0.85');
    svg.appendChild(body);
  }

  if (entryTs > 0) {
    const x = xFor(entryTs);
    const y = entryPrice > 0 ? yFor(entryPrice) : margin.top + plotH / 2;
    const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    circle.setAttribute('cx', x); circle.setAttribute('cy', y); circle.setAttribute('r', 5);
    circle.setAttribute('fill', '#5b8cff');
    svg.appendChild(circle);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', x + 6); t.setAttribute('y', y - 6);
    t.setAttribute('fill', '#93b4ff'); t.setAttribute('font-size', '10');
    t.textContent = 'BUY';
    svg.appendChild(t);
  }
  if (exitTs > 0) {
    const x = xFor(exitTs);
    const y = exitPrice > 0 ? yFor(exitPrice) : margin.top + plotH / 2;
    const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    circle.setAttribute('cx', x); circle.setAttribute('cy', y); circle.setAttribute('r', 5);
    circle.setAttribute('fill', '#f59e0b');
    svg.appendChild(circle);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', x + 6); t.setAttribute('y', y + 14);
    t.setAttribute('fill', '#fbbf24'); t.setAttribute('font-size', '10');
    t.textContent = 'SELL';
    svg.appendChild(t);
  }
}

function securityBadge(sec) {
  const s = (sec || 'UNKNOWN').toUpperCase();
  if (s === 'PASS') return '<span class="b pos">PASS</span>';
  if (s === 'FAIL') return '<span class="b neg">FAIL</span>';
  return '<span class="b warn">UNKNOWN</span>';
}
function stageBadge(stage) {
  const s = (stage || '').toLowerCase();
  if (s === 'shortlisted') return '<span class="b pos">SHORTLISTED</span>';
  if (s === 'rejected') return '<span class="b neg">REJECTED</span>';
  if (s === 'entered') return '<span class="b p">ENTERED</span>';
  if (s === 'evaluated') return '<span class="b dim">EVALUATED</span>';
  if (s === 'discovered') return '<span class="b dim">DISCOVERED</span>';
  return `<span class="b dim">${esc(s.toUpperCase())}</span>`;
}
function nstr2(x, d=2) { return x == null ? '—' : Number(x).toFixed(d); }

async function loadScanner(reset=false) {
  const status = $('sc_status');
  if (reset) { scannerEvents = []; scannerBefore = null; }
  if (status) { status.textContent = 'ładuję…'; status.className = 'hint'; }
  const params = new URLSearchParams();
  params.set('limit', '50');
  params.set('stage', scannerStage || 'all');
  if (scannerQ) params.set('q', scannerQ);
  if (scannerBefore != null) params.set('before', String(scannerBefore));
  try {
    const r = await fetch('/api/scanner?' + params.toString(), {cache: 'no-store'});
    if (!r.ok) throw new Error('http ' + r.status);
    const data = await r.json();
    const rows = Array.isArray(data) ? data : (data.events || []);
    if (reset) scannerEvents = rows; else scannerEvents = scannerEvents.concat(rows);
    if (rows.length) scannerBefore = rows[rows.length-1].ts;
    renderScannerTable();
    if (status) {
      status.textContent = rows.length ? `${scannerEvents.length} zdarzeń` : (scannerEvents.length ? 'brak kolejnych' : 'Brak zdarzeń skanera');
      status.className = scannerEvents.length ? 'hint dim' : 'hint';
    }
  } catch (e) {
    if (status) { status.textContent = 'Dane skanera niedostępne'; status.className = 'hint neg'; }
    const tbody = $('scanner_rows');
    if (tbody && !scannerEvents.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="hint neg">Scanner data unavailable</td></tr>`;
    }
  }
}

function renderScannerTable() {
  const tbody = $('scanner_rows');
  if (!tbody) return;
  if (!scannerEvents.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="hint">No scanner events yet</td></tr>`;
    return;
  }
  tbody.innerHTML = scannerEvents.map(e => `<tr>
    <td>${esc(e.symbol || (e.mint || '').slice(0,8))}</td>
    <td class="num">${e.age_min == null ? '—' : Number(e.age_min).toFixed(0) + ' min'}</td>
    <td class="num">${e.liq_usd == null ? '—' : nstr(e.liq_usd, 0)}</td>
    <td class="num">${e.vol_5m == null ? '—' : nstr(e.vol_5m, 0)}</td>
    <td class="num">${e.txns == null ? '—' : e.txns}</td>
    <td>${securityBadge(e.security)}</td>
    <td>${stageBadge(e.stage)}</td>
    <td>${esc(e.reason || '')}</td>
    <td>${esc(e.arm || '')}</td>
  </tr>`).join('');
}

function showView(name) {
  const target = $('view-' + name) ? name : 'ov';
  document.querySelectorAll('main.view').forEach(m => m.classList.toggle('active', m.id === 'view-' + target));
  document.querySelectorAll('.sidebar button[data-view]').forEach(b => {
    const on = b.dataset.view === target;
    b.classList.toggle('active', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  try { history.replaceState(null, '', '#' + target); } catch (e) {}
  window.scrollTo(0, 0);
  if (target === 'sc') loadScanner(true);
  if (target === 'cp' && typeof refresh === 'function') refresh();
}
document.querySelectorAll('.sidebar button[data-view]').forEach(b => {
  b.addEventListener('click', () => showView(b.dataset.view));
});
if ($('open_setup')) $('open_setup').addEventListener('click', () => openSetup());
showView(location.hash.replace('#', '') || 'ov');
window.addEventListener('hashchange', () => showView(location.hash.replace('#', '') || 'ov'));
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('setup').hidden) closeSetup(); });

setInterval(() => { if ($('auto').checked && !document.hidden) refresh(); }, __REFRESH__);
if (window.__INITIAL__) render(window.__INITIAL__);
if (new URLSearchParams(location.search).has('setup')) { setupAuto = true; openSetup(); }
refresh();
</script>
</body>
</html>
"""


def exposure_warning(host, token, bind=None):
    """Tekst ostrzeżenia, gdy panel (start/stop bota, zapis .env) jest widoczny w sieci bez tokenu.

    ``bind`` to adres, na którym Docker publikuje port (GUI_BIND_ADDRESS); w kontenerze
    panel słucha na 0.0.0.0, co przy porcie tylko na localhost jest bezpieczne.
    """
    local = ("127.0.0.1", "localhost", "::1")
    if token or host in local or bind in local:
        return None
    return (f"UWAGA: panel nasłuchuje na {host} bez GUI_AUTH_TOKEN - każdy w sieci może "
            "uruchomić lub zatrzymać bota i zmienić ustawienia. Ogranicz port do localhost "
            "albo postaw przed panelem proxy z logowaniem.")


def main():
    warning = exposure_warning(HOST, GUI_AUTH_TOKEN, os.getenv("GUI_BIND_ADDRESS"))
    if warning:
        print(warning, flush=True)
    try:
        srv = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        raise SystemExit(f"Nie mogę otworzyć http://{HOST}:{PORT}: {e}\n"
                         f"Ustaw GUI_PORT na inny port, np. GUI_PORT=8766 python gui.py")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"Panel: http://{HOST}:{PORT}  (Ctrl+C kończy panel i bota z panelu)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        if BOT.running():
            print("Zatrzymuję bota uruchomionego z panelu...")
            BOT.stop()


if __name__ == "__main__":
    main()
