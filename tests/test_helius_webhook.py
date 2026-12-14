"""Helius raw webhook: parser of transactions into before/after wallet snapshots."""

import os
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import requests

import dex_bot
import helius_webhook as hw
from ml.ml_base import copy_trading as ct
from ml.ml_base import wallet

W = "Wallet1111"
W2 = "Wallet2222"
MINT = "MintAaaa"


def bal(owner, mint, ui):
    return {"owner": owner, "mint": mint,
            "uiTokenAmount": {"amount": ui, "decimals": 0, "uiAmountString": ui}}


def tx(pre, post, err=None, sig="S1", ts=1000):
    return {"blockTime": ts, "slot": 5, "transaction": {"signatures": [sig]},
            "meta": {"err": err, "preTokenBalances": pre, "postTokenBalances": post}}


class ParserTests(unittest.TestCase):
    def pairs(self, pre, post, **kw):
        return hw.snapshots(tx(pre, post, **kw), {W})

    def test_buy(self):
        prev, cur = self.pairs([], [bal(W, "M", "7")])[0]
        self.assertEqual(prev["holdings"], [])
        self.assertEqual(cur["holdings"][0]["ui_amount"], "7")
        self.assertEqual((cur["timestamp"], cur["latest_signature"]), (1000, "S1"))

    def test_close_and_partial_sell(self):
        self.assertEqual(self.pairs([bal(W, "M", "7")], [])[0][1]["holdings"], [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "0")])[0][1]["holdings"], [])
        cur = self.pairs([bal(W, "M", "7")], [bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 2.0)

    def test_two_accounts_of_one_mint_are_summed(self):
        cur = self.pairs([], [bal(W, "M", "1"), bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 3.0)
        self.assertEqual(cur["holdings"][0]["amount"], "3")

    def test_signature(self):
        self.assertEqual(hw.signature(tx([], [])), "S1")
        for junk in ({}, {"transaction": {"signatures": []}}, "x", None):
            self.assertIsNone(hw.signature(junk))

    def test_ignored(self):
        self.assertEqual(self.pairs([], [bal("other", "M", "7")]), [])
        self.assertEqual(self.pairs([], [bal(W, "M", "7")], err={"x": 1}), [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "7")]), [])
        self.assertEqual(self.pairs([], [bal(W, "M", "7")], ts=None), [])
        # a broken "before" entry must not turn into a fake buy
        self.assertEqual(self.pairs([{"owner": W, "mint": "M"}], [bal(W, "M", "7")]), [])
        for junk in ({}, {"meta": None}, "x", None):
            self.assertEqual(hw.snapshots(junk, {W}), [])

class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = os.path.join(tmp.name, "copy.db")
        self.engine = dex_bot.Engine(persist=False)
        self.engine._copy_trader = ct.CopyTrader(db_path=self.db)
        self.engine._copy_trader.add_watch(W)
        self.engine._copy_act = MagicMock()

    def buy(self, age=0, owners=(W,), **kw):
        return tx([], [bal(o, MINT, "7") for o in owners], ts=time.time() - age, **kw)

    def test_buy_makes_one_signal_and_redelivery_does_nothing(self):
        t = self.buy()
        first = self.engine.copy_webhook_tx(t)
        self.assertEqual([s.action for s in first], [ct.ACTION_BUY])
        self.assertEqual(self.engine.copy_webhook_tx(t), [])
        self.engine._copy_act.assert_called_once()
        self.assertIsNone(wallet.latest_wallet_snapshot(W, db_path=self.db))

    def test_old_event_gives_no_signal(self):
        self.assertEqual(self.engine.copy_webhook_tx(self.buy(age=120)), [])

    def test_failed_write_is_retried_on_redelivery_without_repeating_the_rest(self):
        self.engine._copy_trader.add_watch(W2)
        t = self.buy(owners=(W, W2))
        real = self.engine._copy_trader.check_wallet_atomic

        def flaky(current, previous, **kw):
            if current["address"] == W2:
                raise OSError("database is locked")
            return real(current, previous, **kw)

        with patch.object(self.engine._copy_trader, "check_wallet_atomic", flaky), \
                self.assertLogs("dexbot", "WARNING"):
            self.assertEqual([s.address for s in self.engine.copy_webhook_tx(t)], [W])
        self.assertEqual([s.address for s in self.engine.copy_webhook_tx(t)], [W2])
        self.assertEqual(self.engine._copy_act.call_count, 2)

    def test_errors_are_logged_by_type_only(self):
        trader = self.engine._copy_trader
        for target, name in ((trader, "check_wallet_atomic"), (trader.watchlist, "addresses")):
            with patch.object(target, name, side_effect=OSError("payload-in-message")), \
                    self.assertLogs("dexbot", "WARNING") as logs:
                self.assertEqual(self.engine.copy_webhook_tx(self.buy()), [])
            self.assertIn("OSError", logs.output[0])
            self.assertNotIn("payload-in-message", logs.output[0])

    def test_without_signature_there_is_no_deduplication(self):
        t = self.buy()
        t["transaction"] = {}
        self.engine.copy_webhook_tx(t)
        self.assertTrue(self.engine.copy_webhook_tx(t))

    def test_failed_decision_is_retried_on_redelivery(self):
        del self.engine._copy_act                        # prawdziwa metoda
        self.engine._copy_paper_positions = None         # domyślna baza projektu
        self.engine._copy_paper = None
        decider = self.engine._copy_decider = MagicMock()
        decider.decide_signals.side_effect = [OSError("database is locked"), []]
        t = self.buy()
        with patch.object(self.engine, "_jupiter_adapter"), \
                patch.object(dex_bot, "COPY_DECISION_ENABLED", True):
            with self.assertLogs("dexbot", "WARNING"):
                self.engine.copy_webhook_tx(t)
            self.engine.copy_webhook_tx(t)
            self.assertEqual(self.engine.copy_webhook_tx(t), [])
        self.assertEqual(decider.decide_signals.call_count, 2)
        first, retry = (c.args[0] for c in decider.decide_signals.call_args_list)
        self.assertEqual([s.event_id for s in retry], [s.event_id for s in first])


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.seen, self.got = [], threading.Event()
        self.server = self.serve(self.handle)
        self.http = requests.Session()
        self.http.trust_env = False                      # no proxy for loopback
        self.addCleanup(self.http.close)

    def serve(self, handle):
        server = hw.serve(0, "s3cret", handle, host="127.0.0.1")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def handle(self, item):
        if item == {"n": 1}:
            raise RuntimeError("payload-in-message")
        self.seen.append(item)
        self.got.set()

    def post(self, path="/helius", body=None, auth="s3cret", data=None):
        url = f"http://127.0.0.1:{self.server.server_address[1]}{path}"
        headers = {} if auth is None else {"Authorization": auth}
        return self.http.post(url, json=body, data=data, headers=headers, timeout=5).status_code

    def raw(self, *headers, auth="s3cret", body=b""):
        """Status for a hand-written request; None when the server just closes."""
        lines = ["POST /helius HTTP/1.1", "Host: x", *headers]
        if auth is not None:
            lines.append(f"Authorization: {auth}")
        with socket.create_connection(self.server.server_address, timeout=5) as sock:
            sock.sendall("\r\n".join(lines + ["", ""]).encode("latin-1") + body)
            reply = sock.recv(100)
        return int(reply.split()[1]) if reply else None

    def test_auth_and_limits(self):
        self.assertEqual(self.post(body=[{}], auth=None), 401)
        self.assertEqual(self.post(body=[{}], auth="nope"), 401)
        self.assertEqual(self.post(body=[{}], auth="z\u017c".encode()), 401)   # non-ASCII, not a crash
        self.assertEqual(self.post("/other", body=[{}]), 404)
        self.assertEqual(self.post(data=b"not json"), 400)
        self.assertEqual(self.post(data=b"{}"), 400)                        # not an array
        self.assertEqual(self.post(data=b"[" * 100000), 400)                # too deep to parse
        self.assertEqual(self.raw(f"Content-Length: {6 * 1024 * 1024}"), 413)
        self.assertEqual(self.raw(), 411)
        for bad in ("-1", "abc", "+5", "9" * 5000):
            self.assertEqual(self.raw(f"Content-Length: {bad}"), 400, bad[:10])
        self.assertEqual(self.raw("Content-Length: 1000", auth="nope"), 401)  # body never awaited
        self.assertEqual(self.seen, [])

    def test_events_reach_handler_and_errors_do_not_kill_consumer(self):
        with self.assertLogs("dexbot", "ERROR") as logs:
            self.assertEqual(self.post(body=[{"n": 1}, {"n": 2}]), 200)
            self.assertTrue(self.got.wait(2))
        self.assertEqual(self.seen, [{"n": 2}])
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("payload-in-message", "".join(logs.output))

    def test_full_queue_warns_and_still_answers(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        with patch.object(hw, "QUEUE_SIZE", 1):
            self.server = self.serve(lambda item: (entered.set(), release.wait(5)))
        self.assertEqual(self.post(body=[{}]), 200)
        self.assertTrue(entered.wait(2))
        with self.assertLogs("dexbot", "WARNING"):
            self.assertEqual(self.post(body=[{}, {}, {}]), 200)

    def test_silent_client_is_dropped(self):
        with patch.object(hw.Handler, "timeout", 0.2):
            self.assertIn(self.raw("Content-Length: 10"), (400, None))   # body never sent
            began = time.monotonic()
            with socket.create_connection(self.server.server_address, timeout=5) as sock:
                self.assertEqual(sock.recv(100), b"")
            self.assertLess(time.monotonic() - began, 3)

    def test_trickling_client_is_cut_at_the_deadline(self):
        with patch.object(hw, "DEADLINE_SEC", 0.3), \
                socket.create_connection(self.server.server_address, timeout=0.1) as sock:
            began, closed = time.monotonic(), False
            while not closed and time.monotonic() - began < 3:
                try:
                    sock.sendall(b"P")                   # always inside the socket timeout
                    closed = sock.recv(100) == b""
                except TimeoutError:
                    pass
                except OSError:
                    closed = True
        self.assertTrue(closed)

    def test_connections_over_the_cap_are_closed_at_once(self):
        with patch.object(hw, "MAX_CONNECTIONS", 1):
            self.server = self.serve(self.handle)
        with socket.create_connection(self.server.server_address, timeout=5):   # idle, holds the slot
            with socket.create_connection(self.server.server_address, timeout=2) as extra:
                self.assertEqual(extra.recv(100), b"")
        deadline = time.monotonic() + 3
        while True:                                      # the slot is freed by the handler thread
            try:
                self.assertEqual(self.post(body=[]), 200)
                break
            except requests.ConnectionError:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)

    def test_slot_is_released_when_the_thread_cannot_start(self):
        with patch.object(hw, "MAX_CONNECTIONS", 1):
            self.server = self.serve(self.handle)
        with patch.object(hw.ThreadingHTTPServer, "process_request", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.server.process_request(MagicMock(), ("127.0.0.1", 1))
        self.assertEqual(self.post(body=[]), 200)

    def test_taken_port_and_empty_secret_raise(self):
        with self.assertRaises(OSError):
            hw.serve(self.server.server_address[1], "s", print, host="127.0.0.1")
        with self.assertRaises(ValueError):
            hw.serve(0, "", print, host="127.0.0.1")


class SourceSelectionTests(unittest.TestCase):
    def start(self, env, serve_error=None):
        eng = MagicMock()
        with patch.dict(os.environ, env), \
                patch.object(hw, "serve", side_effect=serve_error) as serve, \
                patch.object(dex_bot, "_start_copy_thread") as poll:
            for key in ("HELIUS_WEBHOOK_SECRET", "HELIUS_WEBHOOK_PORT"):
                if key not in env:
                    os.environ.pop(key, None)
            return dex_bot._start_copy_source(eng), serve, poll, eng

    def test_no_secret_polls(self):
        for env in ({}, {"HELIUS_WEBHOOK_PORT": "8766"}, {"HELIUS_WEBHOOK_SECRET": " "}):
            source, serve, poll, eng = self.start(env)
            self.assertEqual(source, "polling")
            poll.assert_called_once_with(eng)
            serve.assert_not_called()

    def test_secret_and_port_use_webhook_without_polling(self):
        source, serve, poll, eng = self.start(
            {"HELIUS_WEBHOOK_SECRET": "s3cret", "HELIUS_WEBHOOK_PORT": "8766"})
        self.assertEqual(source, "webhook")
        poll.assert_not_called()
        port, secret, handle = serve.call_args.args
        self.assertEqual((port, secret), (8766, "s3cret"))
        stage = []
        eng.copy_webhook_tx.side_effect = lambda item: stage.append(
            (item, dex_bot.COPY_HEARTBEAT.stage, dex_bot.COPY_HEARTBEAT.thread_id))
        handle({"n": 1})
        self.assertEqual(stage, [({"n": 1}, "copy", threading.get_ident())])

    def test_bad_port_or_taken_port_logs_error_and_polls(self):
        cases = [({"HELIUS_WEBHOOK_PORT": p} if p is not None else {}, None)
                 for p in (None, "", "abc", "0", "70000")]
        cases.append(({"HELIUS_WEBHOOK_PORT": "8766"}, OSError("address in use")))
        for env, error in cases:
            with self.subTest(env=env), self.assertLogs("dexbot", "ERROR") as logs:
                source, _, poll, eng = self.start({"HELIUS_WEBHOOK_SECRET": "s3cret", **env}, error)
                self.assertEqual(source, "polling")
                poll.assert_called_once_with(eng)
            self.assertNotIn("s3cret", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
