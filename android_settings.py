"""Validated settings used only by the mobile simulator."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

ARMS = ("momentum_fast", "momentum_slow", "dip_after_pump", "buy_flow")
RUG_FLAGS = ("top10", "single_holder", "high_ownership", "lp_unlocked", "low_liquidity",
             "creator_history", "symbol_mismatch", "missing_metadata")
LIMITS = {
    "phone_tp": ("PHONE_TP", 0, 500), "phone_sl": ("PHONE_SL", 0, 99),
    "phone_trail": ("PHONE_TRAIL", 0, 99), "phone_minutes": ("PHONE_MINUTES", 0, 1440),
    "hour_from": ("PHONE_HOUR_FROM", 0, 23), "hour_until": ("PHONE_HOUR_UNTIL", 24, 24),
    "min_sells": ("PHONE_MIN_SELLS", 3, 100000), "min_buyers": ("PHONE_MIN_BUYERS", 5, 100000),
}


def config(app):
    fields = {k: app.config_get(env, str(default)) for k, (env, default, _) in LIMITS.items()}
    off = app.config_get("PAPER_DISABLED_ARMS", "").split(",")
    fields.update({"use_" + arm: arm not in off for arm in ARMS})
    fields["adaptive"] = app.config_get("PAPER_ADAPTIVE_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
    ignored = {key.strip() for key in app.config_get("RUGCHECK_IGNORE", "").split(",")}
    fields.update({"block_" + key: key not in ignored for key in RUG_FLAGS})
    return fields


def validated(data, changes):
    updates = {}
    if "adaptive" in changes:
        if type(data["adaptive"]) is not bool:
            raise ValueError("Nieprawidłowy tryb adaptacyjny")
        updates["PAPER_ADAPTIVE_MODE"] = str(data["adaptive"]).lower()
    if any("block_" + key in changes for key in RUG_FLAGS):
        if not all(type(data.get("block_" + key)) is bool for key in RUG_FLAGS):
            raise ValueError("Nieprawidłowy filtr RugCheck")
        updates["RUGCHECK_IGNORE"] = ",".join(key for key in RUG_FLAGS if not data["block_" + key])
    for key, (env, default, maximum) in LIMITS.items():
        if key not in changes:
            continue
        text = str(data[key]).strip()
        low = default if key.startswith("min_") else 0
        if not text.isascii() or not text.isdigit() or len(text) > 6 or not low <= int(text) <= maximum:
            raise ValueError(f"{key} · {low}–{maximum}")
        updates[env] = str(int(text))
    if {"hour_from","hour_until"}.intersection(changes):
        if int(data["hour_from"]) == int(data["hour_until"]):
            raise ValueError("Godziny rozpoczęcia i zakończenia muszą się różnić")
    if any("use_" + arm in changes for arm in ARMS):
        if not all(type(data["use_" + arm]) is bool for arm in ARMS):
            raise ValueError("Nieprawidłowy stan strategii")
        updates["PAPER_DISABLED_ARMS"] = ",".join(arm for arm in ARMS if not data["use_" + arm])
    return updates


def active(hour, start, end):
    return start <= hour < end if start < end else hour >= start or hour < end


def apply_rules(arms, env):
    for name, field in (("PHONE_TP","tp"), ("PHONE_SL","sl"), ("PHONE_TRAIL","trail"), ("PHONE_MINUTES","max_min")):
        value = int(env.get(name, "0"))
        if value > 0:
            for rules in arms.values():
                rules[field] = value if field == "max_min" else value / 100


def check_services(url):
    """Probe public reads only. Do not copy URLs or response bodies into the report."""
    import requests
    mint = "So11111111111111111111111111111111111111112"
    endpoints = {
        "Solana RPC": url,
        "Jupiter": "https://lite-api.jup.ag/price/v3?ids=" + mint,
        "DexScreener": "https://api.dexscreener.com/latest/dex/tokens/" + mint,
        "RugCheck": "https://api.rugcheck.xyz/v1/tokens/" + mint + "/report/summary",
    }

    def probe(item):
        name, endpoint = item
        start = monotonic()
        result = dict(name=name, ok=False)
        try:
            if name == "Solana RPC":
                reply = requests.post(endpoint, json={"jsonrpc":"2.0","id":1,"method":"getHealth"},
                                      timeout=5, allow_redirects=False)
            else:
                reply = requests.get(endpoint, timeout=5, allow_redirects=False)
            result["http"] = reply.status_code
            if reply.status_code == 200:
                data = reply.json()
                if isinstance(data, dict):
                    result["ok"] = (data.get("result") == "ok" if name == "Solana RPC" else
                                    mint in data if name == "Jupiter" else
                                    bool(data.get("pairs")) if name == "DexScreener" else
                                    "score" in data or "risks" in data)
        except (ValueError, requests.RequestException):
            pass
        result["ms"] = round((monotonic()-start)*1000)
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(probe, endpoints.items()))
