"""
Warstwa pamięci bota (wzorzec z claudefi).

Po każdej zamkniętej transakcji zapisujemy wynik w kubełku warunków wejścia
(ramię + płynność + wiek + zmianа m5). Z historii powstają lekcje:
  * WARN    - kubełek regularnie przegrywa; blokuje wejścia w podobnych warunkach
  * PATTERN - kubełek regularnie wygrywa; tylko informacja w raporcie
Lekcje mają TTL (WARN 60 dni, PATTERN 90 dni), scalają się przy podobieństwie
>=70% i są usuwane, gdy ich skuteczność spadnie poniżej 30%.

To NIE jest uczenie modelu. To deterministyczna pamięć progowa: te same
warunki wejścia zawsze dają ten sam kubełek, więc wynik jest powtarzalny.

Pliki:
  DEX_MEMORY_STATE (domyślnie dex_memory.json) - aktywne lekcje + statystyki
  DEX_MEMORY_LOG   (domyślnie dex_memory.jsonl) - surowe zdarzenia (audyt)
"""
import os, json, time, logging

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("memory")

STATE_FILE = os.getenv("DEX_MEMORY_STATE", "dex_memory.json")
LOG_FILE = os.getenv("DEX_MEMORY_LOG", "dex_memory.jsonl")
WARN_TTL = float(os.getenv("MEMORY_WARN_TTL_D", "60")) * 86400
PATTERN_TTL = float(os.getenv("MEMORY_PATTERN_TTL_D", "90")) * 86400
MIN_SAMPLES = int(os.getenv("MEMORY_MIN_SAMPLES", "8"))       # ile transakcji, by wyciągnąć wniosek
FAST_SAMPLES = int(os.getenv("MEMORY_FAST_SAMPLES", "3"))     # szybka ścieżka (EMA)
WARN_WIN = float(os.getenv("MEMORY_WARN_WIN", "0.25"))       # poniżej = WARN
PATTERN_WIN = float(os.getenv("MEMORY_PATTERN_WIN", "0.65"))  # powyżej = PATTERN
PRUNE_WIN = float(os.getenv("MEMORY_PRUNE_WIN", "0.30"))      # poniżej = usuń lekcję
RECOVER_WIN = float(os.getenv("MEMORY_RECOVER_WIN", "0.50"))  # powyżej = zdejmij WARN
EMA_ALPHA = float(os.getenv("MEMORY_EMA_ALPHA", "0.35"))      # 0..1, większe = szybsza adaptacja
SHOCK_PCT = float(os.getenv("MEMORY_SHOCK_PCT", "-50"))       # jedna taka strata = natychmiast WARN
SHOCK_TTL = float(os.getenv("MEMORY_SHOCK_TTL_D", "0.25")) * 86400
SHOCK_REASONS = {"rug", "liq-collapse", "brak-tokenów"}
SIM = float(os.getenv("MEMORY_SIM", "0.70"))                  # próg scalania
MAX_LESSONS = int(os.getenv("MEMORY_MAX_LESSONS", "500"))

_state = None      # {"lessons": {key: {...}}}
_dirty = False


def _now():
    return time.time()


def _load():
    global _state
    if _state is not None:
        return _state
    try:
        with open(STATE_FILE) as fh:
            _state = json.load(fh)
    except (OSError, ValueError):
        _state = {}
    _state.setdefault("lessons", {})
    return _state


def _save():
    global _dirty
    if not _dirty:
        return
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(_state, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_FILE)
        _dirty = False
    except OSError as e:
        log.warning(f"nie mogę zapisać pamięci: {e}")


def _band_liq(liq):
    liq = float(liq or 0)
    if liq < 10_000:
        return "liq:<10k"
    if liq < 30_000:
        return "liq:10-30k"
    if liq < 100_000:
        return "liq:30-100k"
    return "liq:100k+"


def _band_age(age_min):
    age = float(age_min or 0)
    if age < 30:
        return "age:<30m"
    if age < 120:
        return "age:30-120m"
    return "age:120m+"


def _band_m5(pc):
    pc = float(pc or 0)
    if pc < 0:
        return "m5:<0"
    if pc < 10:
        return "m5:0-10"
    if pc < 30:
        return "m5:10-30"
    return "m5:30+"


def bucket(arm, liq, age_min, pc_m5):
    """Deterministyczny klucz warunków wejścia."""
    return f"{arm}|{_band_liq(liq)}|{_band_age(age_min)}|{_band_m5(pc_m5)}"


def _tokens(key):
    return set(key.split("|"))


def _similar(a, b):
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _log_event(ev):
    try:
        with open(LOG_FILE, "a") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except OSError:
        pass


def record(arm, liq, age_min, pc_m5, pnl_pct, reason, hold_min, name=None, mint=None):
    """Zapisuje wynik transakcji i aktualizuje lekcje. Wywoływane przy zamknięciu."""
    global _dirty
    st = _load()
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    ev = dict(ts=int(now), arm=arm, key=key, pnl_pct=round(float(pnl_pct), 2),
              reason=reason, hold_min=round(float(hold_min), 1),
              name=name, mint=mint)
    _log_event(ev)

    les = st["lessons"]
    # scalanie: jeśli istnieje podobna lekcja dla tego samego ramienia, dopisz próbki
    target = key
    if target not in les:
        for k, v in les.items():
            if v.get("arm") == arm and _similar(k, key) >= SIM:
                target = k
                break
    item = les.get(target)
    if not item:
        item = les[target] = dict(arm=arm, n=0, wins=0, pnl_sum=0.0,
                                  created=now, updated=now, kind=None, ttl=0,
                                  ema_win=None, ema_pnl=None, shock=False)
    item["n"] += 1
    item["wins"] += 1 if pnl_pct > 0 else 0
    item["pnl_sum"] += float(pnl_pct)
    item["updated"] = now

    # EMA: ostatnie transakcje ważą więcej, więc pamięć szybciej łapie zmianę reżimu
    w = 1.0 if pnl_pct > 0 else 0.0
    if item.get("ema_win") is None:
        item["ema_win"], item["ema_pnl"] = w, float(pnl_pct)
    else:
        item["ema_win"] = EMA_ALPHA * w + (1 - EMA_ALPHA) * item["ema_win"]
        item["ema_pnl"] = EMA_ALPHA * float(pnl_pct) + (1 - EMA_ALPHA) * item["ema_pnl"]
    ew, ep = item["ema_win"], item["ema_pnl"]

    n, mean = item["n"], item["pnl_sum"] / max(item["n"], 1)
    win = item["wins"] / max(item["n"], 1)
    shock = float(pnl_pct) <= SHOCK_PCT or (reason or "").lower() in SHOCK_REASONS

    if shock:
        # jedna katastrofa (rug / zawalenie płynności / -50%) = natychmiastowa blokada
        item["kind"], item["ttl"], item["shock"] = "warn", now + SHOCK_TTL, True
        log.warning(f"pamięć: szok {key} ({pnl_pct:+.0f}%, {reason}) - blokuję na {SHOCK_TTL/86400:.0f} dni")
    elif n >= FAST_SAMPLES and ew < WARN_WIN and ep < 0:
        item["kind"], item["ttl"], item["shock"] = "warn", now + WARN_TTL, False
    elif n >= MIN_SAMPLES and win < WARN_WIN and mean < 0:
        item["kind"], item["ttl"], item["shock"] = "warn", now + WARN_TTL, False
    elif n >= FAST_SAMPLES and ew >= PATTERN_WIN and ep > 0:
        item["kind"], item["ttl"] = "pattern", now + PATTERN_TTL
    elif item.get("kind") == "pattern" and n >= FAST_SAMPLES and ew < PRUNE_WIN:
        # wzorzec przestał działać - usuwamy
        les.pop(target, None)
        _dirty = True
        _save()
        return
    elif item.get("kind") == "warn" and n >= FAST_SAMPLES and ew >= RECOVER_WIN and ep > 0:
        # warunki się poprawiły - zdejmujemy blokadę
        item["kind"], item["ttl"], item["shock"] = None, 0, False
        log.info(f"pamięć: {key} odzyskał skuteczność {ew:.0%} - zdejmuję WARN")
    _dirty = True
    _save()


def cooldown(arm, liq, age_min, pc_m5, minutes=30):
    """Krótka blokada po stracie - nie czekamy na 3 próbki."""
    global _dirty
    st = _load()
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    les = st["lessons"]
    item = les.get(key)
    if not item:
        item = les[key] = dict(arm=arm, n=0, wins=0, pnl_sum=0.0,
                               created=now, updated=now, kind=None, ttl=0,
                               ema_win=None, ema_pnl=None, shock=False)
    item["kind"] = "warn"
    item["ttl"] = now + float(minutes) * 60
    item["shock"] = False
    item["updated"] = now
    _dirty = True
    _save()
    log.info(f"pamięć: cooldown {key} na {minutes} min")


def check(arm, liq, age_min, pc_m5):
    """(ok, powód). False = aktywna lekcja WARN blokuje wejście w tych warunkach."""
    st = _load()
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    les = st["lessons"]
    # dokładny kubełek
    candidates = [key] + [k for k in les if k != key and _similar(k, key) >= SIM and les[k].get("arm") == arm]
    for k in candidates:
        item = les.get(k)
        if not item or item.get("kind") != "warn":
            continue
        if item.get("ttl", 0) < now:          # wygasła
            continue
        n, win, mean = item["n"], item["wins"] / max(item["n"], 1), item["pnl_sum"] / max(item["n"], 1)
        tag = "szok" if item.get("shock") else "stat"
        return False, f"pamięć[{tag}]: {k} wygrywa {win:.0%} z {n} (śr {mean:+.1f}%)"
    return True, ""


def pattern(arm, liq, age_min, pc_m5):
    """True jeśli dla tych warunków jest aktywna lekcja PATTERN (dobry kubełek)."""
    st = _load()
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    les = st["lessons"]
    candidates = [key] + [k for k in les if k != key and _similar(k, key) >= SIM and les[k].get("arm") == arm]
    for k in candidates:
        item = les.get(k)
        if not item or item.get("kind") != "pattern":
            continue
        if item.get("ttl", 0) and item["ttl"] < now:
            continue
        return True
    return False


def trim():
    """Usuwa wygasłe lekcje i przycina zbiór do MAX_LESSONS."""
    global _dirty
    st = _load()
    now = _now()
    les = st["lessons"]
    for k in [k for k, v in les.items() if v.get("ttl", 0) and v["ttl"] < now]:
        les.pop(k, None)
        _dirty = True
    if len(les) > MAX_LESSONS:
        for k in sorted(les, key=lambda x: les[x].get("updated", 0))[:len(les) - MAX_LESSONS]:
            les.pop(k, None)
            _dirty = True
    _save()


def summary(limit=8):
    """Krótkie podsumowanie aktywnych lekcji do logu/reportu."""
    st = _load()
    now = _now()
    rows = []
    for k, v in st["lessons"].items():
        if v.get("kind") not in ("warn", "pattern"):
            continue
        if v.get("ttl", 0) and v["ttl"] < now:
            continue
        win = v["wins"] / max(v["n"], 1)
        ew = v.get("ema_win")
        ew = f"{ew:.0%}" if ew is not None else "-"
        tag = "szok" if v.get("shock") else "stat"
        rows.append((v.get("kind"), k, v["n"], win, v["pnl_sum"] / max(v["n"], 1), ew, tag))
    rows.sort(key=lambda r: (r[0] != "warn", -r[2]))
    return [f"{r[0].upper()}[{r[6]}] {r[1]} n={r[2]} win={r[3]:.0%} ema={r[5]} śr={r[4]:+.1f}%"
            for r in rows[:limit]]
