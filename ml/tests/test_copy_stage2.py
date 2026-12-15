"""Offline testy adaptera wycen Jupiter quote-only (Etap 2 Copy Trading).

Żaden test nie wysyła zapytania do sieci, nie podpisuje i nie wykonuje swapu.
"""

import os
import tempfile
import threading
import time
import unittest

from ml.ml_base import jupiter_quote as jq
from ml.ml_base.jupiter_quote import (
    JupiterQuoteAdapter,
    QuoteResult,
    list_quote_snapshots,
    record_quote_snapshot,
)

SOL = "So11111111111111111111111111111111111111112"
TOKEN = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BAD_JSON = object()


class Clock:
    def __init__(self, start=1000.0):
        self.t = float(start)
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(float(seconds))
        self.t += float(seconds)


class FakeResponse:
    def __init__(self, payload=None, status_code=200, headers=None, text=""):
        self.payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text

    def json(self):
        if self.payload is BAD_JSON:
            raise ValueError("not json")
        return self.payload


class FakeHTTP:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append({
            "url": url,
            "params": dict(params or {}),
            "headers": dict(headers or {}),
            "timeout": timeout,
        })
        if not self.responses:
            raise AssertionError("unexpected extra HTTP call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def order_payload(out=2_000_000, impact=-0.12, first_mint=None, with_route=True,
                  price_impact_key=True):
    route = []
    if with_route:
        route = [{
            "swapInfo": {
                "label": "Raydium",
                "inputMint": first_mint or SOL,
                "outputMint": TOKEN,
                "inAmount": "1000000000",
                "outAmount": str(out),
            },
            "percent": 100,
            "bps": 10000,
        }]
    payload = {
        "mode": "ultra",
        "inputMint": SOL,
        "outputMint": TOKEN,
        "inAmount": "1000000000",
        "outAmount": str(out),
        "otherAmountThreshold": str(int(out * 0.995)),
        "priceImpact": impact,
        "routePlan": route,
        "router": "metis",
        "requestId": "req-stage2",
        "feeBps": 25,
        "platformFee": {"amount": "100000", "feeBps": 10, "feeMint": SOL},
        "signatureFeeLamports": 5000,
        "totalTime": 120,
    }
    if not price_impact_key:
        payload.pop("priceImpact")
        payload["priceImpactPct"] = "-0.0012"
    return payload


def adapter_with(http, clock=None, **kwargs):
    clock = clock or Clock()
    return JupiterQuoteAdapter(
        base_url="https://api.jup.ag/swap/v2",
        http_get=http,
        now=clock.now,
        sleep=clock.sleep,
        **kwargs
    )


class Stage2QuoteOnlyTests(unittest.TestCase):
    def test_quote_only_request_has_no_taker_no_key_and_raw_amount(self):
        http = FakeHTTP(FakeResponse(order_payload()))
        adapter = adapter_with(http)
        q = adapter.quote(SOL, TOKEN, 1_000_000_000, slippage_bps=50)

        self.assertEqual(q.status, jq.STATUS_OK)
        self.assertTrue(q.acceptable)
        self.assertFalse(q.signable)
        self.assertFalse(q.taker_sent)
        self.assertEqual(q.mode, "QUOTE_ONLY")
        self.assertEqual(len(http.calls), 1)
        call = http.calls[0]
        self.assertEqual(call["url"], "https://api.jup.ag/swap/v2/order")
        self.assertEqual(call["params"], {
            "inputMint": SOL,
            "outputMint": TOKEN,
            "amount": "1000000000",
            "slippageBps": "50",
        })
        self.assertNotIn("taker", call["params"])
        self.assertNotIn("payer", call["params"])
        self.assertNotIn("x-api-key", call["headers"])
        self.assertNotIn("execute", call["url"])
        self.assertIn(jq.R_NO_TAKER, q.reason_codes)

    def test_parses_route_fees_impact_and_request_id(self):
        http = FakeHTTP(FakeResponse(order_payload(out=1234567, impact=-0.25)))
        q = adapter_with(http).quote(SOL, TOKEN, 1_000_000_000)

        self.assertEqual(q.out_amount_raw, 1234567)
        self.assertEqual(q.price_impact_pct, -0.25)
        self.assertEqual(q.fee_bps, 25)
        self.assertEqual(q.request_id, "req-stage2")
        self.assertEqual(q.router, "metis")
        self.assertEqual(q.route[0]["label"], "Raydium")
        self.assertEqual(q.route_mints, [SOL, TOKEN])
        self.assertEqual(q.signature_fee_lamports, 5000.0)
        self.assertEqual(q.endpoint, "/order")
        self.assertTrue(q.raw_response)

    def test_deprecated_price_impact_pct_is_not_used_as_percentage_points(self):
        http = FakeHTTP(FakeResponse(order_payload(price_impact_key=False)))
        q = adapter_with(http).quote(SOL, TOKEN, 1_000_000_000)

        self.assertIsNone(q.price_impact_pct)
        self.assertIn(jq.R_DEPRECATED_IMPACT, q.reason_codes)
        self.assertIn(jq.R_PRICE_IMPACT_MISSING, q.reason_codes)

    def test_price_impact_over_limit_is_rejected(self):
        http = FakeHTTP(FakeResponse(order_payload(impact=-12.5)))
        q = adapter_with(http).quote(
            SOL, TOKEN, 1_000_000_000, max_price_impact_pct=10.0
        )

        self.assertEqual(q.status, jq.STATUS_PRICE_IMPACT_TOO_HIGH)
        self.assertFalse(q.acceptable)
        self.assertIn(jq.R_PRICE_IMPACT_TOO_HIGH, q.reason_codes)

    def test_no_route_or_zero_output_is_not_a_fill(self):
        http = FakeHTTP(FakeResponse(order_payload(out=0)))
        q = adapter_with(http).quote(SOL, TOKEN, 1_000_000_000)

        self.assertEqual(q.status, jq.STATUS_NO_ROUTE)
        self.assertEqual(q.out_amount_raw, 0)
        self.assertFalse(q.acceptable)

    def test_route_endpoint_mismatch_is_rejected(self):
        http = FakeHTTP(FakeResponse(order_payload(first_mint=USDC)))
        q = adapter_with(http).quote(SOL, TOKEN, 1_000_000_000)

        self.assertEqual(q.status, jq.STATUS_ROUTE_MINT_MISMATCH)
        self.assertIn(jq.R_ROUTE_ENDPOINT_MISMATCH, q.reason_codes)
        self.assertFalse(q.acceptable)

    def test_unexpected_route_mint_is_rejected_when_whitelist_given(self):
        payload = order_payload()
        payload["routePlan"] = [
            {"swapInfo": {"label": "a", "inputMint": SOL, "outputMint": USDC,
                          "inAmount": "1000000000", "outAmount": "900"},
             "percent": 50, "bps": 5000},
            {"swapInfo": {"label": "b", "inputMint": USDC, "outputMint": TOKEN,
                          "inAmount": "900", "outAmount": "2000000"},
             "percent": 50, "bps": 5000},
        ]
        http = FakeHTTP(FakeResponse(payload))
        q = adapter_with(http).quote(
            SOL, TOKEN, 1_000_000_000, allowed_mints={SOL, TOKEN}
        )

        self.assertEqual(q.status, jq.STATUS_ROUTE_MINT_MISMATCH)
        self.assertIn(jq.R_UNEXPECTED_ROUTE_MINT, q.reason_codes)

    def test_successful_quote_only_blocks_until_reset_if_quota_exhausted(self):
        for remaining in ("19", None, "0"):
            with self.subTest(remaining=remaining):
                clock = Clock()
                headers = {"x-ratelimit-reset": str(clock.t + 45)}
                if remaining is not None:
                    headers["x-ratelimit-remaining"] = remaining
                http = FakeHTTP(FakeResponse(order_payload(), headers=headers),
                                FakeResponse(order_payload()))
                adapter = adapter_with(http, clock, cache_ttl_sec=0)
                self.assertEqual(adapter.quote(SOL, TOKEN, 1_000_000_000).status, jq.STATUS_OK)
                clock.sleep(2.1)
                second = adapter.quote(SOL, TOKEN, 1_000_000_000)
                expected = jq.STATUS_RATE_LIMITED if remaining == "0" else jq.STATUS_OK
                self.assertEqual(second.status, expected)

    def test_http_429_5xx_timeout_and_invalid_json_all_fail_closed(self):
        clock = Clock()
        http = FakeHTTP(
            FakeResponse({}, status_code=429,
                         headers={"x-ratelimit-reset": str(clock.t + 60)}),
            FakeResponse({}, status_code=503),
            TimeoutError("fake timeout"),
            FakeResponse(BAD_JSON),
        )
        adapter = adapter_with(http, clock, cache_ttl_sec=0)
        adapter.limiter.max_wait_sec = 120.0  # test sprawdza statusy HTTP, nie limit czekania

        rate = adapter.quote(SOL, TOKEN, 1_000_000_000)
        self.assertEqual(rate.status, jq.STATUS_RATE_LIMITED)
        self.assertIn(jq.R_RATE_LIMITED_PROVIDER, rate.reason_codes)

        server = adapter.quote(SOL, TOKEN, 2_000_000_000)
        self.assertEqual(server.status, jq.STATUS_PROVIDER_ERROR)
        self.assertTrue(any(jq.R_PROVIDER_HTTP in r for r in [server.reason_codes]))

        timeout = adapter.quote(SOL, TOKEN, 3_000_000_000)
        self.assertEqual(timeout.status, jq.STATUS_TIMEOUT)

        invalid = adapter.quote(SOL, TOKEN, 4_000_000_000)
        self.assertEqual(invalid.status, jq.STATUS_INVALID_RESPONSE)
        self.assertIn(jq.R_INVALID_JSON, invalid.reason_codes)

    def test_cache_is_keyed_by_exact_amount(self):
        http = FakeHTTP(FakeResponse(order_payload(out=2_000_000)),
                        FakeResponse(order_payload(out=4_000_000)))
        adapter = adapter_with(http, cache_ttl_sec=30)

        first = adapter.quote(SOL, TOKEN, 1_000_000_000)
        cached = adapter.quote(SOL, TOKEN, 1_000_000_000)
        other = adapter.quote(SOL, TOKEN, 2_000_000_000)

        self.assertEqual(len(http.calls), 2)
        self.assertFalse(first.cache_hit)
        self.assertTrue(cached.cache_hit)
        self.assertEqual(cached.out_amount_raw, first.out_amount_raw)
        self.assertEqual(other.out_amount_raw, 4_000_000)
        self.assertEqual(http.calls[1]["params"]["amount"], "2000000000")

    def test_stale_quote_is_never_acceptable(self):
        clock = Clock()
        http = FakeHTTP(FakeResponse(order_payload()))
        adapter = adapter_with(http, clock)
        q = adapter.quote(SOL, TOKEN, 1_000_000_000, max_age_sec=10)

        clock.t += 60.0
        stale = adapter._storable(q, clock.now(), 10.0)
        self.assertEqual(stale.status, jq.STATUS_STALE)
        self.assertFalse(stale.acceptable)
        self.assertIn(jq.R_STALE_QUOTE, stale.reason_codes)
        self.assertEqual(stale.quote_age_ms, 60000)

    def test_rate_limiter_respects_keyless_0_5_rps(self):
        clock = Clock()
        http = FakeHTTP(FakeResponse(order_payload(out=2_000_000)),
                        FakeResponse(order_payload(out=4_000_000)))
        adapter = adapter_with(http, clock, cache_ttl_sec=0)

        adapter.quote(SOL, TOKEN, 1_000_000_000)
        adapter.quote(SOL, TOKEN, 2_000_000_000)

        self.assertEqual(len(http.calls), 2)
        self.assertEqual(len(clock.sleeps), 1)
        self.assertGreaterEqual(clock.sleeps[0], 1.9)
        self.assertLessEqual(clock.sleeps[0], 2.1)

    def test_rate_limiter_does_not_sleep_beyond_max_wait(self):
        clock = Clock()
        http = FakeHTTP(FakeResponse(order_payload()))
        adapter = adapter_with(http, clock, cache_ttl_sec=0)
        adapter.limiter.penalize(clock.now() + 120.0)  # np. reset po 429

        q = adapter.quote(SOL, TOKEN, 1_000_000_000)

        self.assertEqual(q.status, jq.STATUS_RATE_LIMITED)
        self.assertEqual(clock.sleeps, [])  # brak długiego sleepa
        self.assertEqual(len(http.calls), 0)

    def test_concurrent_same_key_is_coalesced(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def slow_http(url, params=None, headers=None, timeout=None):
            calls.append(params)
            started.set()
            release.wait(5)
            return FakeResponse(order_payload())

        adapter = adapter_with(slow_http)
        results = [None, None]

        def run(index):
            results[index] = adapter.quote(SOL, TOKEN, 1_000_000_000)

        t1 = threading.Thread(target=run, args=(0,))
        t2 = threading.Thread(target=run, args=(1,))
        t1.start()
        self.assertTrue(started.wait(5))
        t2.start()
        for _ in range(200):
            if len(adapter._inflight) and result_has_coalesced(results):
                break
            time.sleep(0.01)
        release.set()
        t1.join(5)
        t2.join(5)

        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertEqual(len(calls), 1)
        for result in results:
            self.assertIsNotNone(result)
            self.assertTrue(result.acceptable)
        self.assertTrue(any(r and r.coalesced for r in results))

    def test_invalid_request_never_calls_http(self):
        http = FakeHTTP()
        adapter = adapter_with(http)

        bad_amount = adapter.quote(SOL, TOKEN, 0)
        same_mint = adapter.quote(SOL, SOL, 1_000_000_000)

        self.assertEqual(bad_amount.status, jq.STATUS_INVALID_REQUEST)
        self.assertIn(jq.R_INVALID_AMOUNT, bad_amount.reason_codes)
        self.assertEqual(same_mint.status, jq.STATUS_INVALID_REQUEST)
        self.assertIn(jq.R_SAME_MINT, same_mint.reason_codes)
        self.assertEqual(http.calls, [])

    def test_exit_quote_uses_separate_older_max_age(self):
        clock = Clock()
        http = FakeHTTP(FakeResponse(order_payload()))
        adapter = adapter_with(http, clock)
        q = adapter.exit_quote(USDC, TOKEN, 5_000_000)

        self.assertEqual(q.input_mint, TOKEN)
        self.assertEqual(q.output_mint, USDC)
        self.assertEqual(q.max_age_sec, jq.DEFAULT_EXIT_MAX_AGE_SEC)
        self.assertGreater(jq.DEFAULT_EXIT_MAX_AGE_SEC, jq.DEFAULT_ENTRY_MAX_AGE_SEC)

    def test_adapter_has_no_signer_and_no_execute_path(self):
        self.assertFalse(hasattr(jq, "Keypair"))
        self.assertFalse(hasattr(jq, "VersionedTransaction"))
        self.assertFalse(hasattr(jq, "load_keypair"))
        self.assertFalse(hasattr(JupiterQuoteAdapter, "swap"))
        self.assertFalse(hasattr(JupiterQuoteAdapter, "execute"))
        self.assertEqual(jq.QUOTE_ENDPOINT, "/order")
        self.assertEqual(jq.R_NO_TAKER, "NO_TAKER_SENT")

    def test_quote_snapshot_persists_idempotently_in_test_db(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = os.path.join(tmp, "quotes.sqlite3")
            q = QuoteResult(**dict(
                adapter_with(FakeHTTP(FakeResponse(order_payload())))
                .quote(SOL, TOKEN, 1_000_000_000).to_dict(),
                status=jq.STATUS_OK,
            ))
            first = record_quote_snapshot(q, db_path=db, context="paper_entry")
            second = record_quote_snapshot(q, db_path=db, context="paper_entry")
            rows = list_quote_snapshots(db_path=db)

            self.assertEqual(first, second)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["input_mint"], SOL)
            self.assertEqual(rows[0]["out_amount_raw"], 2000000)
            self.assertEqual(rows[0]["context"], "paper_entry")
            self.assertEqual(rows[0]["status"], jq.STATUS_OK)


def result_has_coalesced(results):
    return any(r is not None and r.coalesced for r in results)


if __name__ == "__main__":
    unittest.main()
