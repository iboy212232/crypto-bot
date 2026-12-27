"""
First run: asks for the mode, RPC and (for LIVE only) the wallet, then
saves `.env` with permissions 600. Does not print private keys.

Uruchom:  python tools/setup.py
Without a terminal (e.g. CI):  python tools/setup.py --defaults
"""

# Table of contents (main elements):
# - read_env
# - ask
# - choose
# - valid_rpc
# - wallet_pubkey
# - set_key
# - write_env
# - mask
# - interactive_setup
# - defaults_setup
# - main


import argparse
import getpass
import json
import os
import re
import stat
import sys
from datetime import datetime
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import requests
except ImportError:
    requests = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import envfile
import gmgn
ENV = envfile.env_path()   # on the data volume in the container
EXAMPLE = os.path.join(ROOT, ".env.example")
PUBLIC_RPC = "https://api.mainnet-beta.solana.com"


def read_env(path):
    values = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    values[k.strip()] = v.strip()
    except OSError:
        pass
    return values


def ask(text, default=None, secret=False):
    suffix = f" [{default}]" if default not in (None, "") else ""
    while True:
        try:
            raw = getpass.getpass(f"{text}{suffix}: ") if secret else input(f"{text}{suffix}: ")
        except EOFError:
            return default or ""
        raw = raw.strip()
        if raw:
            return raw
        if default is not None:
            return default
        print("  enter a value (Ctrl+C interrupts)")


def choose(text, options, default="1"):
    print(f"\n{text}")
    for key, label in options:
        print(f"  {key}) {label}")
    while True:
        got = ask("Choice", default)
        if got in dict(options):
            return got
        print("  there is no such option")


def valid_rpc(url):
    if not re.match(r"^https?://", url or ""):
        return False, "the address must start with http:// or https://"
    if requests is None:
        return True, ""
    try:
        r = requests.post(url, timeout=8, json={"jsonrpc": "2.0", "id": 1, "method": "getHealth"})
        data = r.json()
        if data.get("error"):
            return False, f"RPC returned an error: {str(data['error'])[:120]}"
        return True, ""
    except Exception as e:
        return False, f"no RPC response: {str(e)[:120]}"


def wallet_pubkey(kind, value):
    """Validates the key and returns the public address. The private key goes nowhere
    for printing."""
    try:
        from solders.keypair import Keypair
    except ImportError:
        raise SystemExit("solders is missing - run ./setup.sh first (it installs the dependencies).")
    try:
        if kind == "file":
            path = os.path.expanduser(value)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if mode & 0o077:
                try:
                    os.chmod(path, 0o600)
                    print(f"  I fixed the permissions {path} to 600")
                except OSError as e:
                    print(f"  WARNING: {path} has permissions {mode:o}, I cannot change: {e}")
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, list) or len(raw) != 64:
                raise ValueError("the file must be a 64-byte array (solana-keygen format)")
            kp = Keypair.from_bytes(bytes(raw))
            return str(kp.pubkey()), path
        kp = Keypair.from_base58_string(value)
        return str(kp.pubkey()), ""
    except SystemExit:
        raise
    except Exception as e:
        raise ValueError(f"invalid key: {e}")


def set_key(lines, key, value):
    """Replaces the active line KEY=..., does not touch comments or other keys."""
    pattern = re.compile(rf"^{re.escape(key)}\s*=")
    out, found = [], False
    for line in lines:
        if pattern.match(line):
            if not found:
                out.append(f"{key}={value}")
                found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    return out


ENV_BACKUPS_KEEP = 5


def _env_backups():
    """Backups made by write_env, from the oldest."""
    folder, name = os.path.split(os.path.abspath(ENV))
    pattern = re.compile(re.escape(name) + r"\.bak\.\d{8}-\d{6}")
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if pattern.fullmatch(f)]


def write_env(values):
    # A newline in the value would append a separate variable to .env (e.g. LIVE_CONFIRM=YES).
    bad = [key for key, value in values.items() if str(value).splitlines() not in ([], [str(value)])]
    if bad:
        raise SystemExit(f"The value must not contain a newline: {', '.join(bad)}")
    if os.path.exists(ENV):
        backup = f"{ENV}.bak.{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        try:
            with open(ENV, "rb") as src, open(backup, "wb") as dst:
                dst.write(src.read())
            os.chmod(backup, 0o600)
            print(f"\nBackup of the previous .env: {backup}")
            for old in _env_backups()[:-ENV_BACKUPS_KEEP]:      # backups contain keys
                os.remove(old)
        except OSError as e:
            print(f"WARNING: I cannot back up .env: {e}")

    try:
        with open(ENV if os.path.exists(ENV) else EXAMPLE, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as e:
        raise SystemExit(f"I cannot read .env.example: {e}")

    for key, value in values.items():
        lines = set_key(lines, key, value)

    # .env right away 600 - even if the file existed with loose permissions.
    try:
        fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.chmod(ENV, 0o600)
    except OSError as e:
        raise SystemExit(f"I cannot write .env: {e}")


def mask(url):
    if url == PUBLIC_RPC:
        return url
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}/..."
    except ValueError:
        return url


def interactive_setup():
    env = read_env(ENV)
    print("=== cryptobot: first run ===")
    print("Quote (paper + quotes) needs no wallet or account. A wallet is required")
    print("only in live mode (real funds).")
    print("\nAPI keys (Jupiter) are optional - without them the bot works slower,")
    print("but still collects data and learns on paper.")

    mode_choice = choose("Operating mode:", [
        ("1", "quote - paper + real Jupiter quotes, without a wallet [default]"),
        ("2", "live - real transactions (requires a wallet and conscious consent)"),
    ])
    mode = {"1": "quote", "2": "live"}[mode_choice]
    live_confirm = ""
    if mode == "live":
        print("\nWARNING: LIVE uses real funds and may lose them.")
        print("Use a separate wallet with a small amount.")
        if ask("Type YES to continue", "").upper() != "YES":
            print("Not confirmed - quote mode stays.")
            mode = "quote"

    print("\n--- Solana RPC ---")
    print("A public endpoint is enough for reading. Your own (Helius/QuickNode) is")
    print("more stable and less rate-limited - give the full URL with the key.")
    rpc_choice = choose("Where do we get the RPC from?", [
        ("1", f"public: {PUBLIC_RPC} [default]"),
        ("2", "your own URL (Helius, QuickNode, Alchemy etc.)"),
    ])
    if rpc_choice == "2":
        while True:
            rpc = ask("RPC URL (with an API key, if required)", env.get("SOLANA_RPC") or "")
            ok, why = valid_rpc(rpc)
            if ok:
                break
            print(f"  {why}")
            if ask("Use it anyway? (y/N)", "n").lower() == "t":
                break
    else:
        rpc = PUBLIC_RPC

    fallback_default = env.get("SOLANA_RPC_FALLBACKS", "")
    fallback_raw = ask("SOLANA_RPC_FALLBACKS (comma-separated, optional)", fallback_default)
    fallbacks = []
    for candidate in [x.strip() for x in fallback_raw.split(",") if x.strip()]:
        ok, why = valid_rpc(candidate)
        if ok or ask(f"  {candidate}: {why}. Use it anyway? (y/N)", "n").lower() == "t":
            fallbacks.append(candidate)
        else:
            print(f"  skipping: {candidate}")
    fallback_value = ",".join(fallbacks)

    wallet_path = env.get("SOLANA_KEYPAIR_PATH", "")
    wallet_b58 = ""
    if mode == "live":
        print("\n--- Wallet ---")
        print("A JSON file from solana-keygen is recommended (chmod 600). A base58 key also works,")
        print("but keeping it in .env is less safe.")
        source = choose("Where do we get the key from?", [
            ("1", "JSON file (solana-keygen) [recommended]"),
            ("2", "base58 key (typed hidden)"),
        ])
        while True:
            if source == "1":
                wallet_path = ask("Path to the key file", wallet_path or "~/.config/solana/id.json")
                kind, value = "file", wallet_path
            else:
                wallet_b58 = ask("Base58 key (hidden)", "", secret=True)
                kind, value = "b58", wallet_b58
            try:
                pub, _ = wallet_pubkey(kind, value)
                print(f"  wallet: {pub}")
                break
            except ValueError as e:
                print(f"  {e}")
        wallet_pub = pub
    else:
        wallet_pub = ""

    print("\n--- API keys (optional) ---")
    jupiter = ask("JUPITER_API_KEY (Enter skips - the current value stays)", "", secret=True)

    gmgn_key = ask("GMGN_API_KEY (Enter keeps it, - restores the demo)", "", secret=True)
    if gmgn_key and gmgn_key != "-" and not gmgn.valid_key(gmgn_key):
        raise SystemExit("Invalid GMGN API key")

    print("\n--- Position size ---")
    if mode == "live":
        trade_sol = ask("TRADE_SOL per position", env.get("TRADE_SOL") or "0.05")
        amount = {"TRADE_SOL": trade_sol}
    else:
        trade_usd = ask("TRADE_USD per position (paper)", env.get("TRADE_USD") or "10")
        demo = ask("Virtual demo balance (USD)", env.get("DEMO_START_USD") or "1000")
        amount = {"TRADE_USD": trade_usd, "DEMO_START_USD": demo}

    values = {
        "LIVE_MODE": mode,
        "LIVE_CONFIRM": "YES" if mode == "live" else "",
        "SOLANA_RPC": rpc,
        "SOLANA_RPC_FALLBACKS": fallback_value,
        **amount,
    }
    if gmgn_key:
        values["GMGN_API_KEY"] = "" if gmgn_key == "-" else gmgn_key
    if jupiter:
        values["JUPITER_API_KEY"] = jupiter
    if mode == "live":
        values["SOLANA_KEYPAIR_PATH"] = wallet_path if source == "1" else ""
        values["WALLET_PRIVATE_KEY"] = wallet_b58 if source == "2" else ""
    return values, mode, wallet_pub


def defaults_setup():
    return ({
        "LIVE_MODE": "quote",
        "LIVE_CONFIRM": "",
        "SOLANA_RPC": PUBLIC_RPC,
        "SOLANA_RPC_FALLBACKS": "",
        "TRADE_USD": "10",
        "DEMO_START_USD": "1000",
    }, "quote", "")


def main():
    parser = argparse.ArgumentParser(description="The cryptobot first-run wizard")
    parser.add_argument("--defaults", action="store_true",
                        help="save safe demo settings without questions")
    args = parser.parse_args()

    if not os.path.exists(EXAMPLE):
        raise SystemExit(f"Missing {EXAMPLE} - run from the repository directory.")

    if args.defaults and os.path.exists(ENV):
        print(f"{ENV} already exists - --defaults changes nothing.")
        print("Run without --defaults to go through the wizard (the old file goes to a backup).")
        return

    interactive = sys.stdin.isatty() and not args.defaults
    if not interactive and not args.defaults:
        print("No terminal - saving safe demo settings (--defaults).")

    values, mode, wallet_pub = interactive_setup() if interactive else defaults_setup()
    write_env(values)

    print("\n=== ready ===")
    print(f"  mode:        {mode.upper()}")
    print(f"  RPC:         {mask(values['SOLANA_RPC'])}")
    if wallet_pub:
        print(f"  wallet:     {wallet_pub}")
    print(f"  .env:        {ENV} (chmod 600)")
    print("\nDalej:")
    print("  ./venv/bin/python live_check.py    # only before live")
    print("  ./venv/bin/python dex_bot.py")
    print("  ./venv/bin/python gui/app.py       # panel: http://127.0.0.1:8765")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAborted. Nothing was saved.")
        raise SystemExit(1)
