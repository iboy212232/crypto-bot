"""
Transaction execution through the Jupiter Swap API V2 (Meta-Aggregator: /order + /execute).
Used by dex_bot.py.

Flow (per developers.jup.ag documentation):
  GET  /swap/v2/order    - quote; with the taker parameter it also returns a ready transaction to sign
  POST /swap/v2/execute  - you send the signed transaction + requestId, Jupiter sends it and confirms
You do not need your own RPC for sending (RPC is used only to read balances).
Slippage is chosen by Jupiter (RTSE) unless you set ORDER_SLIPPAGE_BPS.

Modes (LIVE_MODE in dex_bot.py): quote (quotes without transactions, without a wallet) | live

Environment variables:
  JUPITER_API_KEY      key from the Jupiter Portal (without a key 0.5 requests/s, free 1/s)
  SOLANA_KEYPAIR_PATH  JSON file from solana-keygen  OR  WALLET_PRIVATE_KEY (base58)
  SOLANA_RPC           balance reads only; a public one is enough, your own is more stable
  JUPITER_RPS          request limit for /order (default 1.0 with a key, 0.5 without)
  ORDER_SLIPPAGE_BPS   empty = automatic RTSE; a number = fixed slippage
  PRIORITY_FEE_LAMPORTS  empty = Jupiter picks; a number = upper limit of the priority fee per transaction
  ROUNDTRIP_MIN        min. return from an immediate buy+sell (anti-honeypot)

Use a SEPARATE wallet with a small amount. Do not put the key in the code.
"""


# Table of contents (sections):
# 1. Configuration and environment variables
# 2. The Jupiter class: quotes, swap, confirmations
# 3. Reading balances and RPC (sol_balance, token_balance, slot)
import os, json, base64, time, random, stat, logging
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # python-dotenv is not required, .env can also be exported in the shell
    pass

try:
    from solders.keypair import Keypair
    from solders.message import to_bytes_versioned
    from solders.transaction import VersionedTransaction
except ImportError:  # Android: no solders; needed only for LIVE (signing)
    Keypair = to_bytes_versioned = VersionedTransaction = None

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


# Below LIVE_MIN_EXIT_SOL (0.005 SOL): a typo must not eat the sell reserve.
MAX_PRIORITY_FEE_LAMPORTS = 4_000_000


def _priority_fee(raw):
    """Priority fee limit in lamports; None = Jupiter picks."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if not (raw.isascii() and raw.isdigit()) or not 0 < int(raw) <= MAX_PRIORITY_FEE_LAMPORTS:
        log.error("PRIORITY_FEE_LAMPORTS must be an integer 1-%d; the fee is chosen by Jupiter",
                  MAX_PRIORITY_FEE_LAMPORTS)
        return None
    return int(raw)


PRIORITY_FEE_LAMPORTS = _priority_fee(os.getenv("PRIORITY_FEE_LAMPORTS"))


class JupiterError(RuntimeError):
    """A Jupiter/RPC error. It never contains the key or the signature.

    ``outcome`` says what is known about the transaction. Default "unknown": it may have landed.
    """

    outcome = "unknown"


class JupiterNotSent(JupiterError):
    """An error before anything was sent: the transaction certainly did not exist on the network."""

    outcome = "not_sent"


class JupiterTxFailed(JupiterError):
    """The chain confirmed (confirmed/finalized) that the transaction failed."""

    outcome = "onchain_failed"


def load_keypair():
    path = os.getenv("SOLANA_KEYPAIR_PATH")
    if path:
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except OSError as e:
            raise JupiterError(f"I cannot read the key file: {e}")
        if mode & 0o077:
            log.warning("File %s has permissions %o - set chmod 600", path, mode)
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as e:
            raise JupiterError(f"I cannot parse the key file: {e}")
        if not isinstance(raw, list) or len(raw) != 64:
            raise JupiterError("the key file must be a 64-byte array (solana-keygen format)")
        return Keypair.from_bytes(bytes(raw))
    b58 = os.getenv("WALLET_PRIVATE_KEY", "").strip()
    if not b58:
        raise JupiterError("no SOLANA_KEYPAIR_PATH or WALLET_PRIVATE_KEY")
    try:
        return Keypair.from_base58_string(b58)
    except Exception as e:
        raise JupiterError(f"WALLET_PRIVATE_KEY is not valid base58: {e}")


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

    # --- helpers
    def _throttle(self):
        wait = max(self._last + 1.0 / RPS - time.time(), self._reset_at - time.time())
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _retry_delay(self, resp, attempt):
        reset = resp.headers.get("x-ratelimit-reset")
        if reset:
            try:
                # reset is the moment one slot frees up in the 60 s window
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
                    raise JupiterError(f"{path}: the response is not JSON")
            if r.status_code == 401:
                raise JupiterError("JUPITER_API_KEY rejected (401) - check the key")
            if r.status_code == 429 or 500 <= r.status_code < 600:
                last = f"{r.status_code} {r.text[:200]}"
                if attempt + 1 < tries:
                    time.sleep(self._retry_delay(r, attempt))
                    continue
            raise JupiterError(f"{path} {r.status_code}: {r.text[:300]}")
        raise JupiterError(f"{path}: failed after {tries} attempts ({last})")

    # --- Jupiter V2: quote / transaction
    def order(self, inp, out, amount, taker=None, slippage_bps=None):
        amount = int(amount)
        if amount <= 0:
            raise JupiterError("amount must be > 0")
        if inp == out:
            raise JupiterError("inputMint == outputMint")
        params = {"inputMint": inp, "outputMint": out, "amount": str(amount)}
        if taker:
            params["taker"] = taker
            if PRIORITY_FEE_LAMPORTS:  # plain quotes (without taker) stay unchanged
                params["priorityFeeLamports"] = str(PRIORITY_FEE_LAMPORTS)
                params["broadcastFeeType"] = "maxCap"
        slip = slippage_bps if slippage_bps is not None else ORDER_SLIPPAGE_BPS
        if slip:
            params["slippageBps"] = str(max(0, min(int(slip), MAX_POSITIVE_SLIPPAGE_BPS)))
        o = self._request("GET", "/order", params=params)
        for k, v in (("inputMint", inp), ("outputMint", out)):
            if o.get(k) and o[k] != v:
                raise JupiterError(f"/order returned a different {k} than ordered")
        try:
            o["_in"], o["_out"] = int(o["inAmount"]), int(o["outAmount"])
        except (KeyError, TypeError, ValueError):
            raise JupiterError(f"/order: no inAmount/outAmount ({str(o)[:200]})")
        o["_fee_bps"] = int(o.get("feeBps") or 0)
        o["_router"] = o.get("router") or "?"
        # V2 priceImpact is already in percentage points; priceImpactPct is a
        # deprecated decimal ratio and must NOT be read as a percentage.
        o["_impact"] = _pct(o.get("priceImpact"))
        return o

    def quote(self, inp, out, amount, slippage_bps=None):
        """A quote without a signature: exactly how much comes out and through which router."""
        o = self.order(inp, out, amount, slippage_bps=slippage_bps)
        return dict(in_amount=o["_in"], out_amount=o["_out"], router=o["_router"],
                    fee_bps=o["_fee_bps"], impact_pct=o["_impact"],
                    impact_unit="pct_points" if o["_impact"] is not None else None,
                    out_per_in=(o["_out"] / o["_in"] if o["_in"] else 0.0))

    def check_entry(self, mint, sol_amount):
        """Anti-honeypot on real quotes: whether it is possible to buy and immediately sell
        and how much is lost (Jupiter fees, including 50 bps for tokens younger than 24h).
        Quotes without a taker consume neither a transaction nor the wallet."""
        lamports = int(sol_amount * 1e9)
        key = (mint, lamports)
        c = self._cache.get(key)
        if c and time.time() - c[0] < CHECK_TTL:
            return c[1]
        try:
            buy = self.quote(SOL, mint, lamports)
            if buy["out_amount"] <= 0:
                raise JupiterError("buy quote = 0")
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
                reason = "no price impact in the Jupiter quote"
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
            res = dict(ok=False, round_trip=0.0, retryable=True, reason=f"no buy/sell route: {e}")
        # a failed quote is kept short, so that a transient failure does not block the token
        self._cache[key] = (time.time() if res["ok"] else time.time() - CHECK_TTL + 30, res)
        return res

    def _sign(self, tx):
        """A partial signature: with JupiterZ the second signature (the market maker) is added by /execute."""
        msg = tx.message
        n = msg.header.num_required_signatures
        if n < 1 or n > len(tx.signatures):
            raise JupiterError("the transaction has an invalid number of signatures")
        me = self.kp.pubkey()
        keys = list(msg.account_keys)[:n]
        if me not in keys:
            raise JupiterError("my wallet is not a signer of this transaction, rejecting")
        sigs = list(tx.signatures)
        sigs[keys.index(me)] = self.kp.sign_message(to_bytes_versioned(msg))
        return VersionedTransaction.populate(msg, sigs)

    def _confirm_sig(self, sig, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                res = self._rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])
                vals = (res or {}).get("value") or []
                st = vals[0] if vals else None
                # An error seen only as "processed" may disappear with the fork,
                # so we decide only after confirmed/finalized.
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
        # The last safeguard: no buy (SOL on entry), regardless of the caller.
        # Sell (token -> SOL) passes.
        if inp == SOL and not live_gate.live_entries_allowed():
            raise JupiterNotSent(live_gate.BLOCK_REASON)
        if not self.kp:
            raise JupiterNotSent("no wallet (quote mode)")
        started = time.perf_counter()
        # Up to and including this point nothing reaches the network: every error is "not_sent".
        try:
            o = self.order(inp, out, amount, taker=self.pub, slippage_bps=slippage_bps)
            tx_b64 = o.get("transaction")
            if not tx_b64:
                raise JupiterNotSent(f"/order did not build a transaction [{o['_router']}] "
                                     f"kod {o.get('errorCode')}: {o.get('errorMessage')}")
            try:
                tx = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
            except Exception as e:
                raise JupiterNotSent(f"I cannot decode the transaction: {e}")
            signed = self._sign(tx)
            signed_b64 = base64.b64encode(bytes(signed)).decode()
        except JupiterNotSent:
            raise
        except Exception as e:
            raise JupiterNotSent(str(e)) from e
        rid = o.get("requestId")

        # --- the standard /execute path ---
        if not rid:
            raise JupiterNotSent(f"/order did not return a requestId [{o['_router']}]")
        # /execute has its own limit bucket and the quote lifetime counts -
        # we add no throttle here, so as not to age the transaction.
        # retries=1: a retry after a timeout/5xx could send the transaction a second time.
        if inp == SOL and not live_gate.live_entries_allowed():
            raise JupiterNotSent("LIVE buys stopped during quoting")
        e = self._request("POST", "/execute", throttle=False, retries=1, json={
            "signedTransaction": signed_b64,
            "requestId": rid,
        })
        if e.get("status") != "Success" or int(e.get("code") or 0) != 0:
            raise JupiterError(f"/execute code {e.get('code')}: "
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

    # --- Convenient wrappers used by dex_bot.py (LIVE).
    # They add no signing and no new key mechanism: they call only
    # existing ``swap`` after prior risk authorisation in the Engine.
    def buy_sol(self, mint, sol_amount, slippage_bps=None):
        """Buy a token for an exact SOL amount (lamports from raw units)."""
        try:
            lamports = int(float(sol_amount) * 1e9)
        except (TypeError, ValueError):
            raise JupiterNotSent("sol_amount is not a number")
        if lamports <= 0:
            raise JupiterNotSent("sol_amount must be > 0")
        return self.swap(SOL, mint, lamports, slippage_bps=slippage_bps)

    def sell_all(self, mint, amount=None, slippage_bps=None):
        """Sell ``amount`` of the token (default the whole balance); no balance = an explicit error."""
        if amount is None:
            amount = self.token_balance(mint)
        if amount <= 0:
            raise JupiterNotSent(f"no balance {mint} to sell")
        return self.swap(mint, SOL, int(amount), slippage_bps=slippage_bps)

    # --- RPC (read-only)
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
                    raise JupiterError(f"RPC {method}: the provider returned an error")
                return j["result"]
            except requests.RequestException as e:
                last = type(e).__name__
                if attempt + 1 < MAX_RETRIES:
                    time.sleep(min(10.0, 0.5 * 2 ** attempt))
                    continue
            except ValueError:
                raise JupiterError(f"RPC {method}: the response is not JSON") from None
        raise JupiterError(f"RPC {method}: failed after {MAX_RETRIES} attempts ({last})")

    def sol_balance(self):
        """SOL balance in lamports. Returns 0 if the address is missing."""
        if not self.pub:
            return 0
        return self._rpc("getBalance", [self.pub, {"commitment": "confirmed"}])["value"]

    def token_balance(self, mint):
        """The balance of a given mint in raw units (SPL and Token-2022)."""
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
