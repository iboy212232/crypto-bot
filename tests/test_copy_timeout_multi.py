"""Hard RPC deadline, copy cycle budget, DexScreener-first multi, watchdog wording."""

import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import requests

import dex_bot
from ml.ml_base import wallet


def ds(address, liq=50_000.0, created=True, price="1"):
    return dict(pairAddress=address, priceUsd=price, liquidity=dict(usd=liq),
                baseToken=dict(address="m-" + address, name=address),
                txns=dict(m5=dict(buys=20, sells=10)),
                pairCreatedAt=int((time.time() - 1800) * 1000) if created else None)


def gt(address):
    return dict(attributes=dict(address=address, base_token_price_usd="2", reserve_in_usd="60000",
                                transactions=dict(m5=dict(buys=20, sells=10, buyers=30))))


class RpcDeadlineTests(unittest.TestCase):
    def test_hung_response_is_abandoned_without_retries(self):
        release = threading.Event()
        self.addCleanup(release.set)
        calls = []

        def hang(*a, **kw):
            calls.append(1)
            release.wait(5)
            raise requests.ConnectionError("late")

        caller = wallet._RpcCaller(endpoint="http://x", deadline_sec=0.2)
        started = time.monotonic()
        with patch.object(requests, "post", hang):
            self.assertIsNone(caller.post("getSignaturesForAddress", ["a"]))
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(len(calls), 1)

    def test_normal_response_still_returns_result(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"result": 7}
        with patch.object(requests, "post", return_value=resp):
            self.assertEqual(wallet._RpcCaller(endpoint="http://x").post("getBalance", ["b"]), 7)


class CopyBudgetTests(unittest.TestCase):
    def test_cycle_stops_at_budget_and_next_one_resumes(self):
        engine = dex_bot.Engine(persist=False)
        engine._copy_trader = MagicMock()
        engine._copy_trader.watchlist.addresses.return_value = ["a", "b", "c", "d", "e"]
        t = [0.0]
        seen = []

        def fetch(addr):
            seen.append(addr)
            t[0] += 25.0
            return None

        engine._copy_tracker = MagicMock(fetch=fetch)
        with patch.object(dex_bot.time, "monotonic", lambda: t[0]), \
                patch.object(dex_bot, "COPY_CYCLE_BUDGET_SEC", 60.0):
            engine.copy_tick()
            self.assertEqual(seen, ["a", "b", "c"])
            engine.copy_tick()
        self.assertEqual(seen[3:], ["d", "e", "a"])


class MultiTests(unittest.TestCase):
    def run_multi(self, pairs, gt_items=(), addrs=("a", "b"), limited=False):
        urls = []

        def fake(url, *a, **kw):
            urls.append(url)
            if "dexscreener" in url:
                return {"pairs": pairs}
            if limited:
                kw["on_429"](1.0)
                return None
            return {"data": list(gt_items)}

        src = dex_bot.LiveSource()
        with patch.object(dex_bot, "get_json", fake), patch.object(dex_bot, "MIN_LIQ", 30_000.0):
            out = {p["pool"]: p for p in src.multi(list(addrs))}
        return src, out, urls

    def test_dexscreener_only_when_no_pool_is_an_entry_candidate(self):
        _, out, urls = self.run_multi([ds("a", liq=5_000), ds("b", liq=5_000)])
        self.assertEqual(set(out), {"a", "b"})
        self.assertEqual(len(urls), 1)
        self.assertIn("dexscreener", urls[0])

    def test_geckoterminal_asked_for_candidates_and_missing_and_wins(self):
        _, out, urls = self.run_multi([ds("a"), ds("b", liq=5_000)], [gt("a"), gt("c")],
                                      addrs=("a", "b", "c"))
        self.assertIn("dexscreener", urls[0])
        self.assertEqual(urls[1].rsplit("/", 1)[1], "a,c")          # candidates first, then missing
        self.assertEqual(out["a"]["buyers"], 30)
        self.assertEqual(out["b"]["_source"], "dexscreener")
        self.assertEqual(out["c"]["_source"], "geckoterminal")

    def test_dexscreener_pair_without_age_goes_to_geckoterminal(self):
        _, out, _ = self.run_multi([ds("a", created=False)], [gt("a")], addrs=("a",))
        self.assertEqual(out["a"]["_source"], "geckoterminal")

    def test_at_most_two_batches_candidates_first_rest_rotates(self):
        asked = []

        def fake(url, *a, **kw):
            if "dexscreener" in url:
                return {"pairs": [ds("cand")] if "cand" in url else []}
            asked.append(url.rsplit("/", 1)[1].split(","))
            return {"data": []}

        missing = [f"m{i}" for i in range(50)]
        src = dex_bot.LiveSource()
        with patch.object(dex_bot, "get_json", fake), patch.object(dex_bot, "MIN_LIQ", 30_000.0), \
                patch.object(dex_bot.time, "sleep"):
            src.multi(missing + ["cand"])
            first, asked[:] = [a for b in asked for a in b], []
            src.multi(missing + ["cand"])
            second = [a for b in asked for a in b]
        self.assertEqual(first, ["cand"] + missing[:19])
        self.assertEqual(second, ["cand"] + missing[19:38])

    def test_429_is_logged_backs_off_and_keeps_dexscreener_data(self):
        with self.assertLogs("dexbot", "WARNING") as logs:
            src, out, urls = self.run_multi([ds("a")], addrs=("a",), limited=True)
        self.assertTrue(any("429" in line for line in logs.output))
        self.assertEqual(out["a"]["_source"], "dexscreener")
        self.assertGreater(src._multi_backoff_until, time.time() + 25)


class WatchdogWordingTests(unittest.TestCase):
    def test_copy_stall_is_not_reported_as_main_loop_stall(self):
        t = [0.0]
        hb = dex_bot.Heartbeat(clock=lambda: t[0], idle="waiting", what="of the copy thread")
        with patch.object(dex_bot, "_notify") as sent, self.assertLogs("dexbot", "WARNING") as logs:
            with hb.timed("copy"):
                t[0] += 181
                hb.check()
        self.assertIn("No progress of the copy thread", logs.output[0])
        self.assertNotIn("main loop", logs.output[0])
        self.assertIn("of the copy thread", sent.call_args[0][2])


if __name__ == "__main__":
    unittest.main()
