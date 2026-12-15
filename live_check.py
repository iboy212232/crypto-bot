#!/usr/bin/env python3
"""
Preflight przed uruchomieniem dex_bot.py w trybie LIVE.

Sprawdza po kolei:
  1. konfigurację (.env) i spójność trybu,
  2. portfel (czy klucz się ładuje; NIGDY nie wypisuje sekretu),
  3. RPC Solany i saldo SOL,
  4. Jupiter /order na parze SOL->USDC (bez podpisu, bez środków),
  5. round-trip SOL->USDC->SOL (jak dużo zjada opłata + poślizg),
  6. stan dex_state.json vs faktyczne salda tokenów.

Uruchomienie:
  python live_check.py
  python live_check.py --trade --amount 0.005 --i-understand

--trade wykonuje PRAWDZIWE kupno i sprzedaż USDC za podaną kwotę SOL.
Bez --i-understand nic nie jest wysyłane. To jedyny moment, w którym ten
skrypt dotyka środków.
"""

# Spis treści (główne elementy):
# - report
# - caution
# - section
# - check_config
# - check_wallet
# - check_rpc
# - check_jupiter
# - check_roundtrip
# - check_state
# - check_trade
# - main


import os, sys, json, time, argparse, math

try:
    from dotenv import load_dotenv
    state_dir = os.path.dirname(os.getenv("DEX_STATE_FILE", ""))
    env_path = os.getenv("ENV_FILE") or os.path.join(state_dir, ".env")
    load_dotenv(env_path if os.path.isfile(env_path) else None)
except ImportError:
    pass

import live_gate
from jupiter_exec import Jupiter, JupiterError, load_keypair, SOL, ROUNDTRIP_MIN

USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
OK, BAD, WARN = "\033[32m✓\033[0m", "\033[31m✗\033[0m", "\033[33m!\033[0m"
fails, warns = [], []


def report(ok, label, detail=""):
    print(f"  {OK if ok else BAD} {label}" + (f"  {detail}" if detail else ""))
    if not ok:
        fails.append(label)
    return ok


def caution(label, detail=""):
    print(f"  {WARN} {label}" + (f"  {detail}" if detail else ""))
    warns.append(label)


def section(title):
    print(f"\n{title}")


def check_config():
    section("1. Konfiguracja")
    mode = os.getenv("LIVE_MODE", "quote").strip().lower()
    mode = "quote" if mode == "off" else mode
    report(mode in ("quote", "live"), "LIVE_MODE", mode)
    if mode == "live":
        report(live_gate.live_entries_allowed(), "zgoda na nowe zakupy",
               "" if live_gate.live_entries_allowed() else live_gate.BLOCK_REASON)
        import dex_bot
        report(dex_bot.LIVE_ARM in dex_bot.ARMS, "LIVE_ARM", dex_bot.LIVE_ARM or "brak")
        for name in ("TRADE_SOL", "LIVE_MAX_OPEN", "LIVE_MIN_SOL", "MAX_RISK_MULT",
                     "MAX_LIVE_LOSS_SOL", "MAX_DAILY_LOSS_SOL", "MAX_POS_LOSS_SOL",
                     "MAX_LIVE_DRAWDOWN_SOL", "MAX_POOL_EXPOSURE_SOL", "MAX_GLOBAL_EXPOSURE_SOL"):
            value = getattr(dex_bot, name)
            report(math.isfinite(value) and value > 0, name, str(value))
        if os.getenv("LIVE_CONFIRM", "").upper() == "YES":
            report(True, "LIVE_CONFIRM", "YES")
        else:
            report(False, "LIVE_CONFIRM", "brak YES - bot odmówi startu")
    if os.getenv("JUPITER_API_KEY"):
        report(True, "JUPITER_API_KEY", "ustawiony (limit planu, nie 0.5 RPS)")
    else:
        caution("JUPITER_API_KEY", "brak - 0.5 zapytania/s, wolne wyjścia z pozycji")
    try:
        rps = float(os.getenv("JUPITER_RPS", "1.0" if os.getenv("JUPITER_API_KEY") else "0.5"))
        report(math.isfinite(rps) and rps > 0, "JUPITER_RPS", str(rps))
    except ValueError:
        report(False, "JUPITER_RPS", "nie jest liczbą")
    if os.getenv("SOLANA_RPC", "").startswith("http"):
        report(True, "SOLANA_RPC", "ustawiony")
    else:
        caution("SOLANA_RPC", "używany publiczny endpoint - może być niestabilny")
    return mode


def check_wallet():
    section("2. Portfel")
    try:
        kp = load_keypair()
    except Exception as e:
        report(False, "klucz", str(e))
        return None
    report(True, "klucz wczytany", f"adres {kp.pubkey()}")
    path = os.getenv("SOLANA_KEYPAIR_PATH")
    if path and os.name == "nt":
        caution("uprawnienia pliku klucza", "sprawdź ACL systemu Windows")
    elif path:
        try:
            import stat
            mode = stat.S_IMODE(os.stat(path).st_mode)
            report(mode & 0o077 == 0, "uprawnienia pliku klucza", oct(mode))
        except OSError as e:
            caution("uprawnienia pliku klucza", str(e))
    else:
        caution("klucz w zmiennej WALLET_PRIVATE_KEY", "lepiej trzymać go w pliku 600")
    return kp


def check_rpc(ex):
    section("3. RPC Solany")
    try:
        t = time.time()
        slot = ex.slot()
        report(True, "getSlot", f"{slot} ({time.time() - t:.2f}s)")
    except Exception as e:
        report(False, "getSlot", type(e).__name__)
        return
    if ex.pub:
        try:
            bal = ex.sol_balance() / 1e9
            report(True, "saldo", f"{bal:.4f} SOL")
            trade = float(os.getenv("TRADE_SOL", "0.05"))
            need = trade * max(1, float(os.getenv("MAX_RISK_MULT", "2"))) + float(os.getenv("LIVE_MIN_SOL", "0.02"))
            report(bal >= need, "wystarczy na 1 pozycję", f"potrzeba {need:.4f} SOL")
        except Exception as e:
            report(False, "saldo", type(e).__name__)


def check_jupiter(ex, lamports):
    section("4. Jupiter /order (wycena, bez podpisu)")
    try:
        t = time.time()
        q = ex.quote(SOL, USDC, lamports)
        dt_ = time.time() - t
        report(q["out_amount"] > 0, "SOL->USDC",
               f"{q['out_amount'] / 1e6:.4f} USDC, router {q['router']}, "
               f"fee {q['fee_bps']} bps, {dt_:.2f}s")
        if dt_ > 3:
            caution("czas odpowiedzi", f"{dt_:.2f}s - za wolno jak na memecoiny")
        return q
    except Exception as e:
        report(False, "SOL->USDC", str(e))
        return None


def check_roundtrip(ex, lamports):
    section("5. Round-trip SOL->USDC->SOL")
    try:
        buy = ex.quote(SOL, USDC, lamports)
        back = ex.quote(USDC, SOL, buy["out_amount"])
        rt = back["out_amount"] / lamports
        report(rt >= 0.98, "koszt natychmiastowego wyjścia",
               f"zwrot {rt:.2%} (strata {(1 - rt):.2%})")
        if rt < 0.98:
            caution("round-trip", "powyżej 2% to dużo nawet na płynnej parze")
        return rt
    except Exception as e:
        report(False, "round-trip", str(e))
        return None


def check_state(ex):
    section("6. Stan bota vs portfel")
    try:
        with open(os.getenv("DEX_STATE_FILE", "dex_state.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        if (not isinstance(s, dict) or not isinstance(s.get("done"), list)
                or not isinstance(s.get("pos"), dict)
                or not all(isinstance(p, dict) for p in s["pos"].values())):
            raise ValueError("nieprawidłowy format stanu bota")
    except FileNotFoundError:
        report(True, "dex_state.json", "brak (pierwszy start)")
        return
    except Exception as e:
        report(False, "dex_state.json", str(e))
        return
    pos = s.get("pos") or {}
    real = {k: v for k, v in pos.items() if v.get("real")}
    report(not (s.get("halted") or s.get("recovery_required")), "brak zatrzymania LIVE")
    report(not s.get("live_review") and not any(p.get("sell_unresolved") for p in real.values()),
           "brak nierozstrzygniętych transakcji")
    report(True, "pozycje", f"{len(pos)} łącznie, {len(real)} prawdziwych")
    if not real:
        return
    if not ex.pub:
        caution("prawdziwe pozycje bez portfela", "nie mogę sprawdzić sald")
        return
    for key, p in real.items():
        try:
            bal = ex.token_balance(p["mint"])
            ok = bal > 0
            report(ok, f"saldo {p.get('name', key)[:30]}", f"{bal} raw")
            if ok and p.get("real_qty") and bal < int(p["real_qty"]):
                report(False, "saldo mniejsze niż zapisane", f"{bal} < {p['real_qty']}")
        except Exception as e:
            report(False, f"saldo {key[:30]}", type(e).__name__)


def check_trade(ex, amount):
    section("7. PRAWDZIWA transakcja testowa")
    if (fails or os.getenv("LIVE_MODE", "").strip().lower() != "live"
            or os.getenv("LIVE_CONFIRM", "").upper() != "YES"
            or not math.isfinite(amount) or not 0 < amount <= min(0.005, float(os.getenv("TRADE_SOL", "0.05")))):
        report(False, "test wymaga poprawnego preflight LIVE i kwoty do min(TRADE_SOL, 0.005)")
        return
    if not live_gate.live_entries_allowed():
        report(False, "transakcja testowa zablokowana", live_gate.BLOCK_REASON)
        return
    if not ex.pub:
        report(False, "portfel", "brak klucza")
        return
    print(f"  kupuję USDC za {amount} SOL, potem od razu sprzedaję...")
    try:
        before = ex.sol_balance() / 1e9
        buy = ex.buy_sol(USDC, amount)
        print(f"  kupno OK: {buy['out_amount'] / 1e6:.4f} USDC | {buy['sig']}")
        if not buy.get("execution_actual") or int(buy["out_amount"]) <= 0:
            report(False, "niepotwierdzona ilość USDC – sprawdź portfel przed sprzedażą")
            return
        sell = ex.sell_all(USDC, amount=buy["out_amount"])
        after = ex.sol_balance() / 1e9
        print(f"  sprzedaż OK: {sell['out_amount'] / 1e9:.6f} SOL | {sell['sig']}")
        loss = before - after
        report(after > before - amount * 0.05,
               "pełny cykl podpisu i /execute",
               f"saldo {before:.4f} -> {after:.4f} SOL (koszt {loss:+.6f})")
    except Exception as e:
        report(False, "transakcja", str(e))


def main():
    fails.clear()
    warns.clear()
    ap = argparse.ArgumentParser()
    ap.add_argument("--trade", action="store_true", help="wyślij prawdziwą transakcję testową")
    ap.add_argument("--amount", type=float, default=float(os.getenv("CHECK_TRADE_SOL", "0.005")))
    ap.add_argument("--i-understand", action="store_true", help="wymagane z --trade")
    a = ap.parse_args()

    print("=== live_check: preflight Jupiter / dex_bot ===")
    mode = check_config()
    kp = check_wallet()
    try:
        ex = Jupiter(kp)
    except Exception as e:
        print(f"\n{BAD} nie mogę utworzyć klienta Jupitera: {e}")
        sys.exit(1)
    check_rpc(ex)
    amount = a.amount if a.trade else float(os.getenv("TRADE_SOL", "0.05"))
    if math.isfinite(amount) and amount >= 1e-9:
        lamports = int(amount * 1e9)
        check_jupiter(ex, lamports)
        check_roundtrip(ex, lamports)
    else:
        report(False, "nieprawidłowa kwota wyceny")
    check_state(ex)

    if a.trade:
        if not a.i_understand:
            print(f"\n{BAD} --trade wymaga --i-understand (realne środki)")
            sys.exit(2)
        if not fails:
            check_trade(ex, a.amount)

    print("\n=== podsumowanie ===")
    if fails:
        print(f"{BAD} {len(fails)} problem(ów): " + ", ".join(fails))
        sys.exit(1)
    if warns:
        print(f"{WARN} {len(warns)} ostrzeżeń: " + ", ".join(warns))
    print(f"{OK} zakończono kontrole w trybie {mode}")


if __name__ == "__main__":
    main()
