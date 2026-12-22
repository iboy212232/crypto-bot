"""
Pierwsze uruchomienie: pyta o tryb, RPC i (tylko dla LIVE) portfel, potem
zapisuje `.env` z uprawnieniami 600. Nie wypisuje prywatnych kluczy.

Uruchom:  python tools/setup.py
Bez terminala (np. CI):  python tools/setup.py --defaults
"""

# Spis treści (główne elementy):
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
ENV = envfile.env_path()   # na wolumenie danych w kontenerze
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
        print("  podaj wartość (Ctrl+C przerywa)")


def choose(text, options, default="1"):
    print(f"\n{text}")
    for key, label in options:
        print(f"  {key}) {label}")
    while True:
        got = ask("Wybór", default)
        if got in dict(options):
            return got
        print("  nie ma takiej opcji")


def valid_rpc(url):
    if not re.match(r"^https?://", url or ""):
        return False, "adres musi zaczynać się od http:// lub https://"
    if requests is None:
        return True, ""
    try:
        r = requests.post(url, timeout=8, json={"jsonrpc": "2.0", "id": 1, "method": "getHealth"})
        data = r.json()
        if data.get("error"):
            return False, f"RPC zwrócił błąd: {str(data['error'])[:120]}"
        return True, ""
    except Exception as e:
        return False, f"brak odpowiedzi RPC: {str(e)[:120]}"


def wallet_pubkey(kind, value):
    """Waliduje klucz i zwraca adres publiczny. Prywatny klucz nigdzie nie trafia
    do wydruku."""
    try:
        from solders.keypair import Keypair
    except ImportError:
        raise SystemExit("Brak solders - najpierw uruchom ./setup.sh (instaluje zależności).")
    try:
        if kind == "file":
            path = os.path.expanduser(value)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if mode & 0o077:
                try:
                    os.chmod(path, 0o600)
                    print(f"  poprawiłem uprawnienia {path} na 600")
                except OSError as e:
                    print(f"  UWAGA: {path} ma uprawnienia {mode:o}, nie mogę zmienić: {e}")
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, list) or len(raw) != 64:
                raise ValueError("plik musi być tablicą 64 bajtów (format solana-keygen)")
            kp = Keypair.from_bytes(bytes(raw))
            return str(kp.pubkey()), path
        kp = Keypair.from_base58_string(value)
        return str(kp.pubkey()), ""
    except SystemExit:
        raise
    except Exception as e:
        raise ValueError(f"niepoprawny klucz: {e}")


def set_key(lines, key, value):
    """Podmienia aktywną linię KEY=..., nie rusza komentarzy ani innych kluczy."""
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
    """Kopie zrobione przez write_env, od najstarszej."""
    folder, name = os.path.split(os.path.abspath(ENV))
    pattern = re.compile(re.escape(name) + r"\.bak\.\d{8}-\d{6}")
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if pattern.fullmatch(f)]


def write_env(values):
    # Znak nowej linii w wartości dopisałby do .env osobną zmienną (np. LIVE_CONFIRM=YES).
    bad = [key for key, value in values.items() if str(value).splitlines() not in ([], [str(value)])]
    if bad:
        raise SystemExit(f"Wartość nie może zawierać nowej linii: {', '.join(bad)}")
    if os.path.exists(ENV):
        backup = f"{ENV}.bak.{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        try:
            with open(ENV, "rb") as src, open(backup, "wb") as dst:
                dst.write(src.read())
            os.chmod(backup, 0o600)
            print(f"\nKopia poprzedniego .env: {backup}")
            for old in _env_backups()[:-ENV_BACKUPS_KEEP]:      # kopie zawierają klucze
                os.remove(old)
        except OSError as e:
            print(f"UWAGA: nie mogę zrobić kopii .env: {e}")

    try:
        with open(ENV if os.path.exists(ENV) else EXAMPLE, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as e:
        raise SystemExit(f"Nie mogę odczytać .env.example: {e}")

    for key, value in values.items():
        lines = set_key(lines, key, value)

    # .env od razu 600 - nawet jeśli plik istniał z luźnymi uprawnieniami.
    try:
        fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.chmod(ENV, 0o600)
    except OSError as e:
        raise SystemExit(f"Nie mogę zapisać .env: {e}")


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
    print("=== cryptobot: pierwsze uruchomienie ===")
    print("Quote (papier + wyceny) nie potrzebuje portfela ani konta. Portfel jest wymagany")
    print("tylko w trybie live (prawdziwe środki).")
    print("\nKlucze API (Jupiter) są opcjonalne - bez nich bot działa wolniej,")
    print("ale nadal zbiera dane i uczy się na papierze.")

    mode_choice = choose("Tryb pracy:", [
        ("1", "quote - papier + prawdziwe wyceny Jupitera, bez portfela [domyślnie]"),
        ("2", "live - prawdziwe transakcje (wymaga portfela i świadomej zgody)"),
    ])
    mode = {"1": "quote", "2": "live"}[mode_choice]
    live_confirm = ""
    if mode == "live":
        print("\nUWAGA: LIVE używa prawdziwych środków i może je stracić.")
        print("Używaj osobnego portfela z małą kwotą.")
        if ask("Wpisz YES, aby kontynuować", "").upper() != "YES":
            print("Nie potwierdzono - zostaje tryb quote.")
            mode = "quote"

    print("\n--- RPC Solany ---")
    print("Publiczny endpoint wystarcza do odczytu. Własny (Helius/QuickNode) jest")
    print("stabilniejszy i mniej limitowany - podaj pełny URL z kluczem.")
    rpc_choice = choose("Skąd bierzemy RPC?", [
        ("1", f"publiczny: {PUBLIC_RPC} [domyślnie]"),
        ("2", "własny URL (Helius, QuickNode, Alchemy itd.)"),
    ])
    if rpc_choice == "2":
        while True:
            rpc = ask("URL RPC (z kluczem API, jeśli wymagany)", env.get("SOLANA_RPC") or "")
            ok, why = valid_rpc(rpc)
            if ok:
                break
            print(f"  {why}")
            if ask("Użyć mimo to? (t/N)", "n").lower() == "t":
                break
    else:
        rpc = PUBLIC_RPC

    fallback_default = env.get("SOLANA_RPC_FALLBACKS", "")
    fallback_raw = ask("SOLANA_RPC_FALLBACKS (przecinek, opcjonalne)", fallback_default)
    fallbacks = []
    for candidate in [x.strip() for x in fallback_raw.split(",") if x.strip()]:
        ok, why = valid_rpc(candidate)
        if ok or ask(f"  {candidate}: {why}. Użyć mimo to? (t/N)", "n").lower() == "t":
            fallbacks.append(candidate)
        else:
            print(f"  pomijam: {candidate}")
    fallback_value = ",".join(fallbacks)

    wallet_path = env.get("SOLANA_KEYPAIR_PATH", "")
    wallet_b58 = ""
    if mode == "live":
        print("\n--- Portfel ---")
        print("Zalecany plik JSON z solana-keygen (chmod 600). Klucz base58 też działa,")
        print("ale trzymanie go w .env jest mniej bezpieczne.")
        source = choose("Skąd bierzemy klucz?", [
            ("1", "plik JSON (solana-keygen) [zalecane]"),
            ("2", "klucz base58 (wpisany ukryty)"),
        ])
        while True:
            if source == "1":
                wallet_path = ask("Ścieżka do pliku klucza", wallet_path or "~/.config/solana/id.json")
                kind, value = "file", wallet_path
            else:
                wallet_b58 = ask("Klucz base58 (ukryty)", "", secret=True)
                kind, value = "b58", wallet_b58
            try:
                pub, _ = wallet_pubkey(kind, value)
                print(f"  portfel: {pub}")
                break
            except ValueError as e:
                print(f"  {e}")
        wallet_pub = pub
    else:
        wallet_pub = ""

    print("\n--- Klucze API (opcjonalne) ---")
    jupiter = ask("JUPITER_API_KEY (Enter pomija - zostaje obecna wartość)", "", secret=True)

    gmgn_key = ask("GMGN_API_KEY (Enter bez zmian, - przywraca demo)", "", secret=True)
    if gmgn_key and gmgn_key != "-" and not gmgn.valid_key(gmgn_key):
        raise SystemExit("Nieprawidłowy klucz API GMGN")

    print("\n--- Rozmiar pozycji ---")
    if mode == "live":
        trade_sol = ask("TRADE_SOL na pozycję", env.get("TRADE_SOL") or "0.05")
        amount = {"TRADE_SOL": trade_sol}
    else:
        trade_usd = ask("TRADE_USD na pozycję (papier)", env.get("TRADE_USD") or "10")
        demo = ask("Wirtualne saldo demo (USD)", env.get("DEMO_START_USD") or "1000")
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
    parser = argparse.ArgumentParser(description="Kreator pierwszego uruchomienia cryptobota")
    parser.add_argument("--defaults", action="store_true",
                        help="zapisz bezpieczne ustawienia demo bez pytań")
    args = parser.parse_args()

    if not os.path.exists(EXAMPLE):
        raise SystemExit(f"Brak {EXAMPLE} - uruchom z katalogu repozytorium.")

    if args.defaults and os.path.exists(ENV):
        print(f"{ENV} już istnieje - --defaults nic nie zmienia.")
        print("Uruchom bez --defaults, aby przejść kreator (stary plik trafi do kopii).")
        return

    interactive = sys.stdin.isatty() and not args.defaults
    if not interactive and not args.defaults:
        print("Brak terminala - zapisuję bezpieczne ustawienia demo (--defaults).")

    values, mode, wallet_pub = interactive_setup() if interactive else defaults_setup()
    write_env(values)

    print("\n=== gotowe ===")
    print(f"  tryb:        {mode.upper()}")
    print(f"  RPC:         {mask(values['SOLANA_RPC'])}")
    if wallet_pub:
        print(f"  portfel:     {wallet_pub}")
    print(f"  .env:        {ENV} (chmod 600)")
    print("\nDalej:")
    print("  ./venv/bin/python live_check.py    # tylko przed live")
    print("  ./venv/bin/python dex_bot.py")
    print("  ./venv/bin/python gui/app.py       # panel: http://127.0.0.1:8765")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nPrzerwano. Niczego nie zapisano.")
        raise SystemExit(1)
