"""
Wykonanie transakcji przez Jupiter Swap API V2 (Meta-Aggregator: /order + /execute).
Używane przez dex_bot.py.

Przepływ (wg dokumentacji developers.jup.ag):
  GET  /swap/v2/order    - wycena; z parametrem taker zwraca też gotową transakcję do podpisu
  POST /swap/v2/execute  - wysyłasz podpisaną transakcję + requestId, Jupiter ją wysyła i potwierdza
Nie potrzeba własnego RPC do wysyłania (RPC służy tylko do odczytu sald).
Slippage dobiera Jupiter (RTSE), chyba że ustawisz ORDER_SLIPPAGE_BPS.

Tryby (LIVE_MODE w dex_bot.py): quote (wyceny bez transakcji, bez portfela) | live

Zmienne środowiskowe:
  JUPITER_API_KEY      klucz z Jupiter Portal (bez klucza 0.5 zapytania/s, darmowy 1/s)
  SOLANA_KEYPAIR_PATH  plik JSON z solana-keygen  ALBO  WALLET_PRIVATE_KEY (base58)
  SOLANA_RPC           tylko odczyt sald; publiczny wystarczy, własny jest stabilniejszy
  JUPITER_RPS          limit zapytań do /order (domyślnie 1.0 z kluczem, 0.5 bez)
  ORDER_SLIPPAGE_BPS   puste = automatyczny RTSE; liczba = sztywny slippage
  ROUNDTRIP_MIN        min. zwrot z natychmiastowego kup+sprzedaj (anty-honeypot)

Używaj OSOBNEGO portfela z małą kwotą. Klucza nie wpisuj w kod.
"""


# Spis treści (sekcje):
# 1. Konfiguracja i zmienne środowiskowe
# 2. Klasa Jupiter: wyceny, swap, potwierdzenia
# 3. Odczyt sald i RPC (sol_balance, token_balance, slot)
# 4. Jito bundles (opcjonalne)
import os, json, base64, time, random, stat, logging
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # python-dotenv nie jest wymagany, .env można też exportować w shellu
    pass

from solders.keypair import Keypair
from solders.message import to_bytes_versioned
from solders.transaction import VersionedTransaction

import live_gate

log = logging.getLogger("jupiter")

SOL = "So11111111111111111111111111111111111111112"
BASE = os.getenv("JUPITER_BASE", "https://api.jup.ag/swap/v2").rstrip("/")
API_KEY = os.getenv("JUPITER_API_KEY")
RPC = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
RPS = float(os.getenv("JUPITER_RPS", "1.0" if API_KEY else "0.5"))
ORDER_SLIPPAGE_BPS = os.getenv("ORDER_SLIPPAGE_BPS") or None
ROUNDTRIP_MIN = float(os.getenv("ROUNDTRIP_MIN", "0.92"))
MAX_JUPITER_IMPACT_PCT = float(os.getenv("MAX_JUPITER_IMPACT_PCT", "10"))
CHECK_TTL = int(os.getenv("JUPITER_CHECK_TTL", "120"))
HTTP_TIMEOUT = float(os.getenv("JUPITER_TIMEOUT", "15"))
MAX_RETRIES = int(os.getenv("JUPITER_RETRIES", "3"))
MAX_POSITIVE_SLIPPAGE_BPS = int(os.getenv("MAX_EXIT_SLIPPAGE_BPS", "1500"))
# --- Jito bundles (opcjonalne, przyspieszają lądowanie transakcji)
JITO_ENABLED = os.getenv("JITO_ENABLED", "").lower() in ("1", "true", "yes")
JITO_TIP_LAMPORTS = int(os.getenv("JITO_TIP_LAMPORTS", "100000"))   # 0.0001 SOL
JITO_BLOCK_ENGINE = os.getenv("JITO_BLOCK_ENGINE", "https://mainnet.block-engine.jito.wtf").rstrip("/")
JITO_TIP_ACCOUNTS = [
    "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyL9Hgv3aY3a",
    "HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe",
    "Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY",
    "ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49",
    "DfXygSm4jCyNCybVYYK6DwvWqjKee8frNaSfRkPA1JjJ",
    "ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt",
    "DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL",
    "3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT",
]


class JupiterError(RuntimeError):
    """Błąd Jupitera/RPC. Nigdy nie zawiera klucza ani podpisu.

    ``outcome`` mówi, co wiadomo o transakcji. Domyślnie "unknown": mogła dojść.
    """

    outcome = "unknown"


class JupiterNotSent(JupiterError):
    """Błąd przed jakimkolwiek wysłaniem: transakcja na pewno nie powstała w sieci."""

    outcome = "not_sent"


class JupiterTxFailed(JupiterError):
    """Łańcuch potwierdził (confirmed/finalized), że transakcja się nie powiodła."""

    outcome = "onchain_failed"


def load_keypair():
    path = os.getenv("SOLANA_KEYPAIR_PATH")
    if path:
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except OSError as e:
            raise JupiterError(f"nie mogę odczytać pliku klucza: {e}")
        if mode & 0o077:
            log.warning("Plik %s ma uprawnienia %o - ustaw chmod 600", path, mode)
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as e:
            raise JupiterError(f"nie mogę sparsować pliku klucza: {e}")
        if not isinstance(raw, list) or len(raw) != 64:
            raise JupiterError("plik klucza musi być tablicą 64 bajtów (format solana-keygen)")
        return Keypair.from_bytes(bytes(raw))
    b58 = os.getenv("WALLET_PRIVATE_KEY", "").strip()
    if not b58:
        raise JupiterError("brak SOLANA_KEYPAIR_PATH lub WALLET_PRIVATE_KEY")
    try:
        return Keypair.from_base58_string(b58)
    except Exception as e:
        raise JupiterError(f"WALLET_PRIVATE_KEY nie jest poprawnym base58: {e}")


def _pct(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Jupiter:
    def __init__(self, keypair=None):
        self.kp = keypair
        self.pub = str(keypair.pubkey()) if keypair else None
        self.h = {"User-Agent": "cryptobot/1.0"}
        if API_KEY:
            self.h["x-api-key"] = API_KEY
        self.s = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8)
        self.s.mount("https://", adapter)
        self._last = 0.0
        self._reset_at = 0.0
        self._cache = {}

    # --- pomocnicze
    def _throttle(self):
        wait = max(self._last + 1.0 / RPS - time.time(), self._reset_at - time.time())
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _retry_delay(self, resp, attempt):
        reset = resp.headers.get("x-ratelimit-reset")
        if reset:
            try:
                # reset to moment zwolnienia jednego slotu w oknie 60 s
                self._reset_at = min(time.time() + 30.0, float(reset) + 0.05)
            except ValueError:
                pass
            return max(0.0, min(30.0, self._reset_at - time.time()))
        after = resp.headers.get("Retry-After")
        if after:
            try:
                return max(0.0, min(30.0, float(after)))
            except ValueError:
                pass
        return min(30.0, 0.5 * 2 ** attempt + random.random() * 0.5)

    def _request(self, method, path, throttle=True, retries=None, **kw):
        url = f"{BASE}{path}"
        tries = max(1, int(retries or MAX_RETRIES))
        last = ""
        for attempt in range(tries):
            if throttle:
                self._throttle()
            try:
                r = self.s.request(method, url, headers=self.h, timeout=HTTP_TIMEOUT, **kw)
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
                if attempt + 1 < tries:
                    time.sleep(min(10.0, 0.5 * 2 ** attempt))
                    continue
                break
            if 200 <= r.status_code < 300:
                try:
                    return r.json()
                except ValueError:
                    raise JupiterError(f"{path}: odpowiedź nie jest JSON")
            if r.status_code == 401:
                raise JupiterError("JUPITER_API_KEY odrzucony (401) - sprawdź klucz")
            if r.status_code == 429 or 500 <= r.status_code < 600:
                last = f"{r.status_code} {r.text[:200]}"
                if attempt + 1 < tries:
                    time.sleep(self._retry_delay(r, attempt))
                    continue
            raise JupiterError(f"{path} {r.status_code}: {r.text[:300]}")
        raise JupiterError(f"{path}: nie udało się po {tries} próbach ({last})")

    # --- Jupiter V2: wycena / transakcja
    def order(self, inp, out, amount, taker=None, slippage_bps=None):
        amount = int(amount)
        if amount <= 0:
            raise JupiterError("amount musi być > 0")
        if inp == out:
            raise JupiterError("inputMint == outputMint")
        params = {"inputMint": inp, "outputMint": out, "amount": str(amount)}
        if taker:
            params["taker"] = taker
        slip = slippage_bps if slippage_bps is not None else ORDER_SLIPPAGE_BPS
        if slip:
            params["slippageBps"] = str(max(0, min(int(slip), MAX_POSITIVE_SLIPPAGE_BPS)))
        o = self._request("GET", "/order", params=params)
        for k, v in (("inputMint", inp), ("outputMint", out)):
            if o.get(k) and o[k] != v:
                raise JupiterError(f"/order zwrócił inny {k} niż zamówiono")
        try:
            o["_in"], o["_out"] = int(o["inAmount"]), int(o["outAmount"])
        except (KeyError, TypeError, ValueError):
            raise JupiterError(f"/order: brak inAmount/outAmount ({str(o)[:200]})")
        o["_fee_bps"] = int(o.get("feeBps") or 0)
        o["_router"] = o.get("router") or "?"
        # V2 priceImpact is already in percentage points; priceImpactPct is a
        # deprecated decimal ratio and must NOT be read as a percentage.
        o["_impact"] = _pct(o.get("priceImpact"))
        return o

    def quote(self, inp, out, amount, slippage_bps=None):
        """Wycena bez podpisu: ile dokładnie wyjdzie i jakim routerem."""
        o = self.order(inp, out, amount, slippage_bps=slippage_bps)
        return dict(in_amount=o["_in"], out_amount=o["_out"], router=o["_router"],
                    fee_bps=o["_fee_bps"], impact_pct=o["_impact"],
                    impact_unit="pct_points" if o["_impact"] is not None else None,
                    out_per_in=(o["_out"] / o["_in"] if o["_in"] else 0.0))

    def check_entry(self, mint, sol_amount):
        """Anty-honeypot na prawdziwych wycenach: czy da się kupić i od razu sprzedać
        i ile się traci (opłaty Jupitera, w tym 50 bps dla tokenów młodszych niż 24h).
        Wyceny bez taker nie zużywają transakcji ani portfela."""
        lamports = int(sol_amount * 1e9)
        key = (mint, lamports)
        c = self._cache.get(key)
        if c and time.time() - c[0] < CHECK_TTL:
            return c[1]
        try:
            buy = self.quote(SOL, mint, lamports)
            if buy["out_amount"] <= 0:
                raise JupiterError("wycena kupna = 0")
            back = self.quote(mint, SOL, buy["out_amount"])
            rt = back["out_amount"] / lamports
            impact = buy["impact_pct"]
            # V2 `priceImpact` is in percentage points. Legacy callers/tests
            # may still pass a decimal ratio; the marker distinguishes them.
            impact_pct = None
            if impact is not None:
                if buy.get("impact_unit") == "pct_points":
                    impact_pct = abs(impact)
                else:
                    impact_pct = abs(impact) * 100.0
            impact_ok = (
                impact_pct is not None
                and impact_pct <= MAX_JUPITER_IMPACT_PCT
            )
            ok = rt >= ROUNDTRIP_MIN and impact_ok
            if rt < ROUNDTRIP_MIN:
                reason = f"round-trip {rt:.1%} < {ROUNDTRIP_MIN:.0%}"
            elif impact is None:
                reason = "brak price impact w wycenie Jupitera"
            elif not impact_ok:
                reason = (
                    f"Jupiter price impact {impact_pct:.1f}% "
                    f"> {MAX_JUPITER_IMPACT_PCT:.1f}%"
                )
            else:
                reason = "ok"
            res = dict(ok=ok, round_trip=round(rt, 4),
                       router=buy["router"], fee_bps=buy["fee_bps"], impact=buy["impact_pct"],
                       reason=reason)
        except Exception as e:
            res = dict(ok=False, round_trip=0.0, reason=f"brak trasy kup/sprzedaj: {e}")
        # nieudaną wycenę trzymamy krótko, żeby chwilowa awaria nie blokowała tokena
        self._cache[key] = (time.time() if res["ok"] else time.time() - CHECK_TTL + 30, res)
        return res

    def _sign(self, tx):
        """Częściowy podpis: przy JupiterZ drugi podpis (market makera) dodaje /execute."""
        msg = tx.message
        n = msg.header.num_required_signatures
        if n < 1 or n > len(tx.signatures):
            raise JupiterError("transakcja ma niepoprawną liczbę podpisów")
        me = self.kp.pubkey()
        keys = list(msg.account_keys)[:n]
        if me not in keys:
            raise JupiterError("mój portfel nie jest podpisującym tej transakcji, odrzucam")
        sigs = list(tx.signatures)
        sigs[keys.index(me)] = self.kp.sign_message(to_bytes_versioned(msg))
        return VersionedTransaction.populate(msg, sigs)

    # --- Jito bundles
    def _tip_account(self):
        return random.choice(JITO_TIP_ACCOUNTS)

    def latest_blockhash(self):
        r = self._rpc("getLatestBlockhash", [{"commitment": "confirmed"}])
        return r["value"]["blockhash"]

    def _tip_tx_b64(self, blockhash_str):
        from solders.pubkey import Pubkey
        from solders.system_program import transfer, TransferParams
        from solders.message import MessageV0
        from solders.transaction import VersionedTransaction
        from solders.hash import Hash
        tip_acct = Pubkey.from_string(self._tip_account())
        ix = transfer(TransferParams(from_pubkey=self.kp.pubkey(),
                                    to_pubkey=tip_acct, lamports=JITO_TIP_LAMPORTS))
        bh = Hash.from_string(blockhash_str)
        msg = MessageV0.try_compile(self.kp.pubkey(), [ix], [], bh)
        tx = VersionedTransaction(msg, [self.kp])
        return base64.b64encode(bytes(tx)).decode()

    def _jito_submit(self, txs_b64):
        url = f"{JITO_BLOCK_ENGINE}/api/v1/bundles"
        payload = {"jsonrpc": "2.0", "id": 1, "method": "sendBundle",
                   "params": [txs_b64, {"encoding": "base64"}]}
        try:
            r = self.s.post(url, json=payload, timeout=HTTP_TIMEOUT,
                            headers={"Content-Type": "application/json"})
        except requests.RequestException as e:
            raise JupiterError(f"Jito sieć: {type(e).__name__}: {e}")
        if r.status_code >= 400:
            raise JupiterError(f"Jito HTTP {r.status_code}: {r.text[:200]}")
        try:
            j = r.json()
        except ValueError:
            raise JupiterError(f"Jito odpowiedź nie-JSON: {r.text[:200]}")
        if "error" in j and j["error"]:
            raise JupiterError(f"Jito bundle error: {j['error']}")
        return j.get("result")

    def _confirm_sig(self, sig, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                res = self._rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])
                vals = (res or {}).get("value") or []
                st = vals[0] if vals else None
                # Błąd widziany tylko jako "processed" może zniknąć z forkiem,
                # więc rozstrzygamy dopiero po confirmed/finalized.
                if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
                    if st.get("err"):
                        raise JupiterTxFailed(f"tx failed on-chain: {st['err']}")
                    return True
            except JupiterError:
                raise
            except Exception:
                pass
            time.sleep(1.0)
        return False

    def swap(self, inp, out, amount, slippage_bps=None):
        # Ostatnia zapora: żadne kupno (SOL na wejściu), niezależnie od wywołującego.
        # Sprzedaż (token -> SOL) przechodzi.
        if inp == SOL and not live_gate.live_entries_allowed():
            raise JupiterNotSent(live_gate.BLOCK_REASON)
        if not self.kp:
            raise JupiterNotSent("brak portfela (tryb quote)")
        started = time.perf_counter()
        # Do tego miejsca włącznie nic nie trafia do sieci: każdy błąd to "not_sent".
        try:
            o = self.order(inp, out, amount, taker=self.pub, slippage_bps=slippage_bps)
            tx_b64 = o.get("transaction")
            if not tx_b64:
                raise JupiterNotSent(f"/order nie zbudował transakcji [{o['_router']}] "
                                     f"kod {o.get('errorCode')}: {o.get('errorMessage')}")
            try:
                tx = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
            except Exception as e:
                raise JupiterNotSent(f"nie mogę zdekodować transakcji: {e}")
            signed = self._sign(tx)
            signed_b64 = base64.b64encode(bytes(signed)).decode()
        except JupiterNotSent:
            raise
        except Exception as e:
            raise JupiterNotSent(str(e)) from e
        try:
            swap_sig = str(signed.signatures[0]) if signed.signatures else None
        except Exception:
            swap_sig = None
        rid = o.get("requestId")

        jito_attempted = False
        # --- ścieżka Jito bundle (opcjonalna, szybsze lądowanie) ---
        router_low = (o.get("_router") or "").lower()
        if JITO_ENABLED and swap_sig and router_low not in ("jupiterz",):
            bundle_id = None
            try:
                bh = self.latest_blockhash()
                tip_b64 = self._tip_tx_b64(bh)
                jito_attempted = True
                bundle_id = self._jito_submit([signed_b64, tip_b64])
            except Exception as e:
                log.warning(f"[JITO] submit nieudany, fallback /execute: {e}")
            if bundle_id is not None:
                log.info(f"[JITO] bundle {bundle_id} (sig {swap_sig})")
                if not self._confirm_sig(swap_sig, timeout=30):
                    # nie potwierdzono - nie ponawiamy (ryzyko podwójnego wysłania)
                    raise JupiterError(f"Jito bundle nie potwierdzony w 30s (sig {swap_sig})")
                quote_out = int(o["_out"])
                return dict(sig=swap_sig,
                            in_amount=int(o["_in"]), out_amount=quote_out,
                            route_in=int(o["_in"]), route_out=int(o["_out"]),
                            router=o["_router"], fee_bps=o["_fee_bps"], impact_pct=o["_impact"],
                            via="jito", quote_in_amount=int(o["_in"]),
                            quote_out_amount=quote_out, execution_actual=False,
                            execution_ms=round((time.perf_counter() - started) * 1000, 1),
                            output_delta_pct=None)

        # --- ścieżka standardowa /execute ---
        if not rid:
            # Po nieudanym zgłoszeniu do Jito bundle mógł jednak dotrzeć.
            error = JupiterError if jito_attempted else JupiterNotSent
            raise error(f"/order nie zwrócił requestId [{o['_router']}]")
        # /execute ma własny bucket limitów i liczy się czas życia kwotingu -
        # nie dodajemy tu throttle, żeby nie postarzać transakcji.
        # retries=1: ponowienie po timeoucie/5xx mogłoby wysłać transakcję drugi raz.
        e = self._request("POST", "/execute", throttle=False, retries=1, json={
            "signedTransaction": signed_b64,
            "requestId": rid,
        })
        if e.get("status") != "Success" or int(e.get("code") or 0) != 0:
            raise JupiterError(f"/execute kod {e.get('code')}: "
                              f"{e.get('error') or e.get('status')} (sig {e.get('signature')})")
        actual_in, actual_out = int(e["totalInputAmount"]), int(e["totalOutputAmount"])
        quote_out = int(o["_out"])
        return dict(sig=e["signature"],
                    in_amount=actual_in,
                    out_amount=actual_out,
                    route_in=int(e.get("inputAmountResult") or e["totalInputAmount"]),
                    route_out=int(e.get("outputAmountResult") or e["totalOutputAmount"]),
                    router=o["_router"], fee_bps=o["_fee_bps"], impact_pct=o["_impact"],
                    via="jupiter", quote_in_amount=int(o["_in"]),
                    quote_out_amount=quote_out, execution_actual=True,
                    execution_ms=round((time.perf_counter() - started) * 1000, 1),
                    output_delta_pct=round((actual_out / quote_out - 1) * 100, 4)
                    if quote_out else None)

    # --- Wygodne wrappery używane przez dex_bot.py (LIVE).
    # Nie dodają podpisywania ani nowego mechanizmu kluczy: wywołują wyłącznie
    # istniejący ``swap`` po uprzedniej autoryzacji ryzyka w Engine.
    def buy_sol(self, mint, sol_amount, slippage_bps=None):
        """Kup token za dokładną kwotę SOL (lamporty z raw units)."""
        try:
            lamports = int(float(sol_amount) * 1e9)
        except (TypeError, ValueError):
            raise JupiterNotSent("sol_amount nie jest liczbą")
        if lamports <= 0:
            raise JupiterNotSent("sol_amount musi być > 0")
        return self.swap(SOL, mint, lamports, slippage_bps=slippage_bps)

    def sell_all(self, mint, amount=None, slippage_bps=None):
        """Sprzedaj ``amount`` tokena (domyślnie całe saldo); brak salda = jawny błąd."""
        if amount is None:
            amount = self.token_balance(mint)
        if amount <= 0:
            raise JupiterNotSent(f"brak salda {mint} do sprzedaży")
        return self.swap(mint, SOL, int(amount), slippage_bps=slippage_bps)

    # --- RPC (tylko odczyt)
    def _rpc(self, method, params):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        last = ""
        for attempt in range(MAX_RETRIES):
            try:
                r = self.s.post(RPC, json=body, timeout=HTTP_TIMEOUT)
                if r.status_code == 429 or 500 <= r.status_code < 600:
                    last = f"{r.status_code}"
                    if attempt + 1 < MAX_RETRIES:
                        time.sleep(min(10.0, 0.5 * 2 ** attempt))
                        continue
                j = r.json()
                if "error" in j:
                    raise JupiterError(f"RPC {method}: {j['error']}")
                return j["result"]
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
                if attempt + 1 < MAX_RETRIES:
                    time.sleep(min(10.0, 0.5 * 2 ** attempt))
                    continue
            except ValueError as e:
                raise JupiterError(f"RPC {method}: odpowiedź nie jest JSON ({e})")
        raise JupiterError(f"RPC {method}: nie udało się po {MAX_RETRIES} próbach ({last})")

    def sol_balance(self):
        """Saldo SOL w lamportach. Zwraca 0 jeśli brakuje adresu."""
        if not self.pub:
            return 0
        return self._rpc("getBalance", [self.pub, {"commitment": "confirmed"}])["value"]

    def token_balance(self, mint):
        """Saldo danego mint w jednostkach raw (SPL i Token-2022)."""
        r = self._rpc("getTokenAccountsByOwner", [self.pub, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        total = 0
        for a in r["value"]:
            try:
                total += int(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
            except (KeyError, TypeError, ValueError):
                continue
        return total

    def slot(self):
        return self._rpc("getSlot", [{"commitment": "confirmed"}])
