#!/usr/bin/env python3
"""
Preflight before running dex_bot.py in LIVE mode.

Checks in order:
  1. configuration (.env) and mode consistency,
  2. wallet (whether the key loads; NEVER prints the secret),
  3. Solana RPC and the SOL balance,
  4. Jupiter /order on the SOL- pair>USDC (without a signature, without funds),
  5. round-trip SOL->USDC->SOL (how much the fee eats + slippage),
  6. dex_state.json state vs actual token balances.

Running:
  python live_check.py
  python live_check.py --trade --amount 0.005 --i-understand

--trade performs a REAL buy and sell of USDC for the given SOL amount.
Without --i-understand nothing is sent. This is the only moment in which this
the script touches funds.
"""

# Table of contents (main elements):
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
        report(live_gate.live_entries_allowed(), "consent for new buys",
               "" if live_gate.live_entries_allowed() else live_gate.BLOCK_REASON)
        import dex_bot
        report(dex_bot.LIVE_ARM in dex_bot.ARMS, "LIVE_ARM", dex_bot.LIVE_ARM or "none")
        for name in ("TRADE_SOL", "LIVE_MAX_OPEN", "LIVE_MIN_SOL", "MAX_RISK_MULT",
                     "MAX_LIVE_LOSS_SOL", "MAX_DAILY_LOSS_SOL", "MAX_POS_LOSS_SOL",
                     "MAX_LIVE_DRAWDOWN_SOL", "MAX_POOL_EXPOSURE_SOL", "MAX_GLOBAL_EXPOSURE_SOL"):
            value = getattr(dex_bot, name)
            report(math.isfinite(value) and value > 0, name, str(value))
        if os.getenv("LIVE_CONFIRM", "").upper() == "YES":
            report(True, "LIVE_CONFIRM", "YES")
        else:
            report(False, "LIVE_CONFIRM", "no YES - the bot will refuse to start")
    if os.getenv("JUPITER_API_KEY"):
        report(True, "JUPITER_API_KEY", "set (plan limit, not 0.5 RPS)")
    else:
        caution("JUPITER_API_KEY", "none - 0.5 requests/s, slow position exits")
    try:
        rps = float(os.getenv("JUPITER_RPS", "1.0" if os.getenv("JUPITER_API_KEY") else "0.5"))
        report(math.isfinite(rps) and rps > 0, "JUPITER_RPS", str(rps))
    except ValueError:
        report(False, "JUPITER_RPS", "is not a number")
    if os.getenv("SOLANA_RPC", "").startswith("http"):
        report(True, "SOLANA_RPC", "set")
    else:
        caution("SOLANA_RPC", "a public endpoint is used - it may be unstable")
    return mode


def check_wallet():
    section("2. Wallet")
    try:
        kp = load_keypair()
    except Exception as e:
        report(False, "key", str(e))
        return None
    report(True, "key loaded", f"address {kp.pubkey()}")
    path = os.getenv("SOLANA_KEYPAIR_PATH")
    if path and os.name == "nt":
        caution("key file permissions", "check the Windows ACL")
    elif path:
        try:
            import stat
            mode = stat.S_IMODE(os.stat(path).st_mode)
            report(mode & 0o077 == 0, "key file permissions", oct(mode))
        except OSError as e:
            caution("key file permissions", str(e))
    else:
        caution("key in the WALLET_PRIVATE_KEY variable", "better to keep it in a 600 file")
    return kp


def check_rpc(ex):
    section("3. Solana RPC")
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
            report(True, "balance", f"{bal:.4f} SOL")
            trade = float(os.getenv("TRADE_SOL", "0.05"))
            need = trade * max(1, float(os.getenv("MAX_RISK_MULT", "2"))) + float(os.getenv("LIVE_MIN_SOL", "0.02"))
            report(bal >= need, "enough for 1 position", f"needed {need:.4f} SOL")
        except Exception as e:
            report(False, "balance", type(e).__name__)


def check_jupiter(ex, lamports):
    section("4. Jupiter /order (quote, no signature)")
    try:
        t = time.time()
        q = ex.quote(SOL, USDC, lamports)
        dt_ = time.time() - t
        report(q["out_amount"] > 0, "SOL->USDC",
               f"{q['out_amount'] / 1e6:.4f} USDC, router {q['router']}, "
               f"fee {q['fee_bps']} bps, {dt_:.2f}s")
        if dt_ > 3:
            caution("response time", f"{dt_:.2f}s - too slow for memecoins")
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
        report(rt >= 0.98, "cost of an immediate exit",
               f"return {rt:.2%} (strata {(1 - rt):.2%})")
        if rt < 0.98:
            caution("round-trip", "above 2% is a lot even on a liquid pair")
        return rt
    except Exception as e:
        report(False, "round-trip", str(e))
        return None


def check_state(ex):
    section("6. Bot state vs wallet")
    try:
        with open(os.getenv("DEX_STATE_FILE", "dex_state.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        if (not isinstance(s, dict) or not isinstance(s.get("done"), list)
                or not isinstance(s.get("pos"), dict)
                or not all(isinstance(p, dict) for p in s["pos"].values())):
            raise ValueError("invalid bot state format")
    except FileNotFoundError:
        report(True, "dex_state.json", "none (first start)")
        return
    except Exception as e:
        report(False, "dex_state.json", str(e))
        return
    pos = s.get("pos") or {}
    real = {k: v for k, v in pos.items() if v.get("real")}
    report(not (s.get("halted") or s.get("recovery_required")), "no LIVE stop")
    report(not s.get("live_review") and not any(p.get("sell_unresolved") for p in real.values()),
           "no unresolved trades")
    report(True, "positions", f"{len(pos)} in total, {len(real)} real")
    if not real:
        return
    if not ex.pub:
        caution("real positions without a wallet", "I cannot check the balances")
        return
    for key, p in real.items():
        try:
            bal = ex.token_balance(p["mint"])
            ok = bal > 0
            report(ok, f"balance {p.get('name', key)[:30]}", f"{bal} raw")
            if ok and p.get("real_qty") and bal < int(p["real_qty"]):
                report(False, "balance smaller than recorded", f"{bal} < {p['real_qty']}")
        except Exception as e:
            report(False, f"balance {key[:30]}", type(e).__name__)


def check_trade(ex, amount):
    section("7. A REAL test transaction")
    if (fails or os.getenv("LIVE_MODE", "").strip().lower() != "live"
            or os.getenv("LIVE_CONFIRM", "").upper() != "YES"
            or not math.isfinite(amount) or not 0 < amount <= min(0.005, float(os.getenv("TRADE_SOL", "0.05")))):
        report(False, "the test requires a valid LIVE preflight and an amount up to min(TRADE_SOL, 0.005)")
        return
    if not live_gate.live_entries_allowed():
        report(False, "test transaction blocked", live_gate.BLOCK_REASON)
        return
    if not ex.pub:
        report(False, "wallet", "no key")
        return
    print(f"  I am buying USDC for {amount} SOL, then I sell right away...")
    try:
        before = ex.sol_balance() / 1e9
        buy = ex.buy_sol(USDC, amount)
        print(f"  buy OK: {buy['out_amount'] / 1e6:.4f} USDC | {buy['sig']}")
        if not buy.get("execution_actual") or int(buy["out_amount"]) <= 0:
            report(False, "unconfirmed USDC amount - check the wallet before selling")
            return
        sell = ex.sell_all(USDC, amount=buy["out_amount"])
        after = ex.sol_balance() / 1e9
        print(f"  sale OK: {sell['out_amount'] / 1e9:.6f} SOL | {sell['sig']}")
        loss = before - after
        report(after > before - amount * 0.05,
               "full signing cycle and /execute",
               f"balance {before:.4f} -> {after:.4f} SOL (cost {loss:+.6f})")
    except Exception as e:
        report(False, "transaction", str(e))


def main():
    fails.clear()
    warns.clear()
    ap = argparse.ArgumentParser()
    ap.add_argument("--trade", action="store_true", help="send a real test transaction")
    ap.add_argument("--amount", type=float, default=float(os.getenv("CHECK_TRADE_SOL", "0.005")))
    ap.add_argument("--i-understand", action="store_true", help="required with --trade")
    a = ap.parse_args()

    print("=== live_check: preflight Jupiter / dex_bot ===")
    mode = check_config()
    kp = check_wallet()
    try:
        ex = Jupiter(kp)
    except Exception as e:
        print(f"\n{BAD} I cannot create the Jupiter client: {e}")
        sys.exit(1)
    check_rpc(ex)
    amount = a.amount if a.trade else float(os.getenv("TRADE_SOL", "0.05"))
    if math.isfinite(amount) and amount >= 1e-9:
        lamports = int(amount * 1e9)
        check_jupiter(ex, lamports)
        check_roundtrip(ex, lamports)
    else:
        report(False, "invalid quote amount")
    check_state(ex)

    if a.trade:
        if not a.i_understand:
            print(f"\n{BAD} --trade requires --i-understand (real funds)")
            sys.exit(2)
        if not fails:
            check_trade(ex, a.amount)

    print("\n=== summary ===")
    if fails:
        print(f"{BAD} {len(fails)} problem(s): " + ", ".join(fails))
        sys.exit(1)
    if warns:
        print(f"{WARN} {len(warns)} warnings: " + ", ".join(warns))
    print(f"{OK} finished checks in mode {mode}")


if __name__ == "__main__":
    main()
