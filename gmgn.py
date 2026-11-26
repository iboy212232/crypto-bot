"""Opcjonalne źródło danych GMGN (Smart Money, KOL, trenches).

GMGN OpenAPI daje bogatsze dane o nowych memecoinach niż GeckoTerminal:
liczba smart money, KOL-e, bundler rate, rug ratio, liczba holderów.
Działa tylko gdy ustawisz GMGN_API_KEY. Bez klucza bot używa GeckoTerminal.

Dokumentacja: https://github.com/GMGNAI/gmgn-skills
Host API: https://openapi.gmgn.ai
"""

# Spis treści (główne elementy):
# - available
# - _auth_params
# - _headers
# - trenches
# - token_security
# - _num
# - safety


import os, time, uuid, json, logging, math

import requests

log = logging.getLogger("gmgn")

GMGN_HOST = "https://openapi.gmgn.ai"
GMGN_API_KEY = os.getenv("GMGN_API_KEY", "").strip()
GMGN_PRESET = os.getenv("GMGN_PRESET", "strict").strip() or "strict"

# Progi weryfikacji bezpieczeństwa tokena (GMGN token/security).
SAFE_MAX_TOP10 = float(os.getenv("SAFE_MAX_TOP10", "0.5"))      # top-10 holderzy (0..1)
SAFE_MAX_TAX_PCT = float(os.getenv("SAFE_MAX_TAX_PCT", "10"))   # buy/sell tax %
SAFE_MIN_LP_BURN = float(os.getenv("SAFE_MIN_LP_BURN", "0.5"))  # spalony/zlokowany LP (0..1)
SAFE_REJECT_FLAGS = os.getenv("SAFE_REJECT_FLAGS", "true").lower() in ("1", "true", "yes")

# Presety filtrów (zgodne z gmgn-cli). "strict" = bezpieczne + smart money.
PRESETS = {
    "safe": {"max_rug_ratio": 0.3, "max_bundler_rate": 0.3, "max_insider_ratio": 0.3},
    "smart-money": {"min_smart_degen_count": 1},
    "strict": {"max_rug_ratio": 0.3, "max_bundler_rate": 0.3, "max_insider_ratio": 0.3,
               "min_smart_degen_count": 1, "min_volume_24h": 1000},
}


def available():
    """Czy GMGN jest skonfigurowany (jest klucz API)."""
    return bool(GMGN_API_KEY)


def _auth_params():
    """GMGN wymaga timestamp + client_id w query (autoryzacja 'exist')."""
    return {"timestamp": int(time.time()), "client_id": str(uuid.uuid4())}


def _headers():
    return {"X-APIKEY": GMGN_API_KEY, "Content-Type": "application/json",
            "User-Agent": "cryptobot/gmgn"}


def trenches(chain="sol", limit=40, preset=None):
    """Pobiera nowe tokeny z GMGN trenches i mapuje je na format bota.

    Zwraca listę słowników o tych samych polach co parse_pool() w dex_bot.py,
    plus dodatkowe pola z prefiksem '_' (smart money, KOL, rug, bundler, holders).
    Zwraca [] gdy brak klucza albo błąd - bot wtedy używa GeckoTerminal.
    """
    if not available():
        return []

    if preset is None:
        preset = GMGN_PRESET
    filters = dict(PRESETS.get(preset, PRESETS["strict"]))
    body = {"version": "v2", "new_creation": {
        "filters": ["offchain", "onchain"],
        "launchpad_platform_v2": True,
        "limit": limit,
        **filters,
    }}

    try:
        r = requests.post(f"{GMGN_HOST}/v1/trenches",
                          params={"chain": chain, **_auth_params()},
                          json=body, headers=_headers(), timeout=15)
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
    except Exception as e:
        log.warning(f"GMGN trenches: {e}")
        return []

    now = time.time()
    out = []
    for t in (data.get("new_creation") or []):
        addr = t.get("address")
        pool = t.get("pool_address")
        if not addr or not pool:
            continue
        created = t.get("created_timestamp") or 0
        age_min = (now - created) / 60.0 if created else 1e9

        # przybliżony % zmiany ceny z serii mk (ostatnia vs 6 świec temu)
        mk = (t.get("mk") or {}).get("v") or []
        pc_m5 = 0.0
        if len(mk) >= 6 and mk[-6]:
            try:
                pc_m5 = (mk[-1] / mk[-6] - 1) * 100.0
            except (TypeError, ValueError, ZeroDivisionError):
                pc_m5 = 0.0

        out.append({
            "pool": pool,
            "mint": addr,
            "name": t.get("name") or addr[:6],
            "price": float(t.get("price") or 0),
            "liq": float(t.get("liquidity") or 0),
            "age": age_min,
            "pc_m5": pc_m5,
            "pc_h1": 0.0,
            "buys": int(t.get("buys_24h") or 0),
            "sells": 0,
            "buyers": int(t.get("holder_count") or 0),
            "sellers": 0,
            "_source": "gmgn",
            "_flow_window": "24h",
            # sygnały smart money (używane przez filtry / logi)
            "_smart": int(t.get("smart_degen_count") or 0),
            "_kol": int(t.get("renowned_count") or 0),
            "_rug": float(t.get("rug_ratio") or 0),
            "_bundler": float(t.get("bundler_trader_amount_rate") or 0),
            "_holders": int(t.get("holder_count") or 0),
        })
    log.debug(f"GMGN trenches: {len(out)} kandydatów")
    return out


def token_security(mint):
    """Opcjonalny szczegółowy raport bezpieczeństwa (rug ratio, honeypot itd.)."""
    if not available():
        return None
    try:
        r = requests.get(f"{GMGN_HOST}/v1/token/security",
                         params={"chain": "sol", "address": mint, **_auth_params()},
                         headers=_headers(), timeout=10)
        r.raise_for_status()
        return (r.json() or {}).get("data")
    except Exception as e:
        log.debug(f"GMGN security {mint}: {e}")
        return None


def _num(v):
    if isinstance(v, bool):
        return float(v)
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def safety(mint):
    """(ok, reason) from GMGN token/security; missing report fails closed."""
    d = token_security(mint)
    if not isinstance(d, dict) or not d:
        return False, "GMGN: brak danych bezpieczeństwa"

    # GMGN's documented token/security response does not define can_sell or
    # can_not_sell. On SOL these fields can be returned as 0/0 for ordinary
    # tokens, so they are not evidence of an unsellable token. QUOTE/LIVE entry
    # still requires the executable Jupiter check in dex_bot.py.

    if _num(d.get("honeypot")) or _num(d.get("is_honeypot")):
        return False, "GMGN: honeypot"
    if _num(d.get("blacklist")) or _num(d.get("is_blacklist")):
        return False, "GMGN: blacklist"
    for k in ("buy_tax", "sell_tax", "average_tax"):
        v = _num(d.get(k))
        # GMGN documents tax fields as ratios (0.03 means 3%). Preserve
        # compatibility with older percentage-valued payloads above 1.
        tax_pct = v * 100 if v is not None and 0 <= v <= 1 else v
        if tax_pct is not None and tax_pct > SAFE_MAX_TAX_PCT:
            return False, f"GMGN: {k} {tax_pct:g}% > {SAFE_MAX_TAX_PCT:g}%"
    if (_num(d.get("high_tax")) or 0) > 0:
        return False, "GMGN: wysoki podatek"

    top10 = _num(d.get("top_10_holder_rate"))
    if top10 is not None and top10 > SAFE_MAX_TOP10:
        return False, f"GMGN: top-10 {top10:.0%} > {SAFE_MAX_TOP10:.0%}"

    if d.get("renounced_mint") is False:
        return False, "GMGN: mint nie zrzeczony"
    if d.get("renounced_freeze_account") is False:
        return False, "GMGN: freeze nie zrzeczony"

    burn_status = d.get("burn_status")
    if burn_status is not None:
        burn = 1.0 if str(burn_status).strip().lower() == "burn" else 0.0
    else:
        # Compatibility with prior provider payloads. Current GMGN docs use
        # burn_status rather than burn_ratio.
        burn = _num(d.get("burn_ratio")) or 0.0
    lock = d.get("lock_summary") or {}
    if burn < SAFE_MIN_LP_BURN and not lock.get("is_locked"):
        return False, f"GMGN: LP spalony {burn:.0%} < {SAFE_MIN_LP_BURN:.0%} i niezablokowany"

    flags = d.get("flags") or []
    if SAFE_REJECT_FLAGS and flags:
        return False, f"GMGN: flagi ryzyka {flags}"

    return True, "ok"
