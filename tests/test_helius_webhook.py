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

    def test_change_records_event_age_for_the_report(self):
        del hw._ages[:]
        self.pairs([], [bal(W, "M", "7")])
        self.pairs([bal(W, "M", "7")], [bal(W, "M", "7")])        # no change: nothing recorded
        self.assertEqual(len(hw._ages), 1)
        self.assertGreater(hw._ages[0], 1e6)                       # ts=1000 is long ago

    def test_close_and_partial_sell(self):
        self.assertEqual(self.pairs([bal(W, "M", "7")], [])[0][1]["holdings"], [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "0")])[0][1]["holdings"], [])
        cur = self.pairs([bal(W, "M", "7")], [bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 2.0)

    def test_two_accounts_of_one_mint_are_summed(self):
        cur = self.pairs([], [bal(W, "M", "1"), bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 3.0)
        self.assertEqual(cur["holdings"][0]["amount"], "3")

    def test_parse_failure_is_logged_by_type_only(self):
        broken = tx([], [{"owner": W, "mint": "M",
                          "uiTokenAmount": {"amount": "payload-in-message", "decimals": 0}}])
        with self.assertLogs("dexbot", "WARNING") as logs:
            self.assertEqual(hw.snapshots(broken, {W}), [])
        self.assertIn("ValueError", logs.output[0])
        self.assertNotIn("payload-in-message", "".join(logs.output))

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

    def test_decision_failure_never_logs_the_rpc_url(self):
        del self.engine._copy_act
        self.engine._copy_paper_positions = None
        decider = self.engine._copy_decider = MagicMock(db_path=self.db)
        decider.decide_signals.side_effect = OSError(HELIUS_RPC)
        with patch.object(self.engine, "_jupiter_adapter"), \
                patch.object(dex_bot, "COPY_DECISION_ENABLED", True), \
                self.assertLogs("dexbot", "WARNING") as logs:
            self.assertFalse(self.engine._copy_act(W, [MagicMock()]))
        self.assertIn("OSError", logs.output[0])
        self.assertNotIn(KEY, "".join(logs.output))

    def test_failed_decision_is_retried_on_redelivery(self):
        del self.engine._copy_act                        # a real method
        self.engine._copy_paper_positions = None         # the default project database
        self.engine._copy_paper = None
        decider = self.engine._copy_decider = MagicMock(db_path=self.db)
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

    def test_counters_and_report_line(self):
        self.assertEqual(self.post(body=[{}], auth="nope"), 401)
        self.assertEqual(self.post(body=[{"a": 1}, {"a": 2}]), 200)
        deadline = time.monotonic() + 3
        while len(self.seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((self.server.received, self.server.rejected), (2, 1))
        del hw._ages[:]
        with patch.object(hw.time, "sleep", side_effect=[None, StopIteration]), \
                self.assertLogs("dexbot", "INFO") as logs, self.assertRaises(StopIteration):
            hw.report(self.server, 600)
        self.assertIn("transactions 2, rejected (401) 1, signals 0", logs.output[0])
        self.assertIn("wallet changes 0, no changes", logs.output[0])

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
        with patch.object(hw, "HEADER_DEADLINE_SEC", 0.3), \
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

    def slow_post(self, body):
        """Authorised request whose body arrives byte by byte, 0.2 s apart."""
        head = f"POST /helius HTTP/1.1\r\nAuthorization: s3cret\r\nContent-Length: {len(body)}\r\n\r\n"
        with socket.create_connection(self.server.server_address, timeout=5) as sock:
            sock.sendall(head.encode())
            try:
                for byte in body:
                    time.sleep(0.2)
                    sock.sendall(bytes([byte]))
                return sock.recv(100)
            except OSError:
                return b""

    def test_authorised_slow_body_survives_the_header_deadline(self):
        with patch.object(hw, "HEADER_DEADLINE_SEC", 0.3):
            self.assertIn(b" 200 ", self.slow_post(b"[   ]"))

    def test_authorised_client_is_still_cut_at_the_full_deadline(self):
        with patch.object(hw, "DEADLINE_SEC", 0.3):
            self.assertNotIn(b" 200 ", self.slow_post(b"[      ]"))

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
            for key in ("HELIUS_WEBHOOK_SECRET", "HELIUS_WEBHOOK_PORT", "HELIUS_WEBHOOK_ID"):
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


KEY = "k3y-secret"
HOOK = "0f1e2d3c-aaaa-bbbb-cccc-123456789abc"
HELIUS_RPC = f"https://mainnet.helius-rpc.com/?api-key={KEY}"


def reply(body=None, status=200):
    return MagicMock(status_code=status, json=MagicMock(return_value=body))


class EnsureActiveTests(unittest.TestCase):
    def run_it(self, get, patched=None, hook=HOOK):
        with patch.object(hw.requests, "get", side_effect=[get]) as g, \
                patch.object(hw.requests, "patch", side_effect=[patched or reply()]) as p:
            return hw.ensure_active(hook, KEY), g, p

    def test_api_key_only_from_helius_rpc_host(self):
        self.assertEqual(hw.api_key(HELIUS_RPC), KEY)
        for url in ("", "https://api.mainnet-beta.solana.com", "https://mainnet.helius-rpc.com/",
                    f"https://helius-rpc.com.evil.io/?api-key={KEY}",
                    f"https://evil-helius-rpc.com/?api-key={KEY}", "http://["):
            self.assertIsNone(hw.api_key(url), url)

    def test_active_webhook_is_left_alone(self):
        result, get, patched = self.run_it(reply({"active": True}))
        self.assertEqual(result, "active")
        patched.assert_not_called()
        self.assertEqual(get.call_args.args, (f"https://mainnet.helius-rpc.com/v0/webhooks/{HOOK}",))
        self.assertEqual(get.call_args.kwargs,
                         {"params": {"api-key": KEY}, "timeout": 10, "allow_redirects": False})

    def test_disabled_webhook_is_enabled_once(self):
        result, get, patched = self.run_it(reply({"active": False}))
        self.assertEqual(result, "enabled")
        patched.assert_called_once_with(get.call_args.args[0], json={"active": True}, **get.call_args.kwargs)

    def test_missing_active_field_changes_nothing(self):
        for body in ({}, {"active": "false"}, {"active": None}, []):
            with self.assertLogs("dexbot", "WARNING") as logs:
                result, _, patched = self.run_it(reply(body))
            self.assertIn("unknown", logs.output[0])
            self.assertEqual(result, "unknown", body)
            patched.assert_not_called()

    def test_failures_are_errors_and_never_log_the_key(self):
        boom = requests.ConnectionError(f"url: /v0/webhooks/{HOOK}?api-key={KEY}")
        cases = [(boom, None, "ConnectionError"), (reply({"active": False}), boom, "ConnectionError"),
                 (reply(status=401), None, "401"), (reply(status=302), None, "302"),
                 (reply({"active": False}), reply(status=500), "500")]
        for get, patched, expected in cases:
            with self.assertLogs("dexbot", "WARNING") as logs:
                result = self.run_it(get, patched)[0]
            self.assertEqual(result, "error")
            self.assertIn(expected, "".join(logs.output))
            self.assertNotIn(KEY, "".join(logs.output))

    def test_non_json_200_is_an_error_without_the_key(self):
        response = requests.Response()
        response.status_code, response._content = 200, f"<html>{KEY}</html>".encode()
        with self.assertLogs("dexbot", "WARNING") as logs:
            result, _, patched = self.run_it(response)
        self.assertEqual(result, "error")
        patched.assert_not_called()
        self.assertNotIn(KEY, "".join(logs.output))

    def test_suspicious_id_makes_no_request(self):
        for hook in ("", "../x", "a/b", "a?b=1", "a#b", "abc\n", "a%2F"):
            with self.assertLogs("dexbot", "WARNING") as logs:
                result, get, patched = self.run_it(reply({"active": True}), hook=hook)
            self.assertEqual(result, "error", hook)
            get.assert_not_called()
            patched.assert_not_called()
            self.assertNotIn(KEY, "".join(logs.output))


class Stop(BaseException):
    pass


class WebhookWatchTests(unittest.TestCase):
    def start(self, env, rpc=HELIUS_RPC):
        with patch.dict(os.environ, {"HELIUS_WEBHOOK_SECRET": "s", "HELIUS_WEBHOOK_PORT": "8766", **env}), \
                patch.object(hw, "serve"), patch.object(dex_bot, "RPC", rpc), \
                patch.object(dex_bot.threading, "Thread") as thread:
            if "HELIUS_WEBHOOK_ID" not in env:
                os.environ.pop("HELIUS_WEBHOOK_ID", None)
            self.assertEqual(dex_bot._start_copy_source(MagicMock()), "webhook")
        return thread

    @staticmethod
    def started(thread, target):
        return [c for c in thread.call_args_list if c.kwargs["target"] is target]

    def test_id_starts_daemon_thread(self):
        thread = self.start({"HELIUS_WEBHOOK_ID": f" {HOOK} "})
        (call,) = self.started(thread, dex_bot._watch_webhook)
        self.assertTrue(call.kwargs["daemon"])
        self.assertEqual(call.kwargs["args"], (HOOK, KEY))
        self.assertEqual(thread.return_value.start.call_count, 2)   # watch + stats

    def test_stats_thread_always_starts(self):
        (call,) = self.started(self.start({}), hw.report)
        self.assertTrue(call.kwargs["daemon"])

    def test_no_id_or_no_key_starts_no_watch(self):
        self.assertEqual(self.started(self.start({}), dex_bot._watch_webhook), [])
        with self.assertLogs("dexbot", "WARNING"):
            thread = self.start({"HELIUS_WEBHOOK_ID": HOOK}, "https://api.mainnet-beta.solana.com")
        self.assertEqual(self.started(thread, dex_bot._watch_webhook), [])

    def test_loop_checks_hourly_and_survives_errors(self):
        with patch.object(hw, "ensure_active", side_effect=[RuntimeError(KEY), "active"]) as ensure, \
                patch.object(dex_bot.time, "sleep", side_effect=[None, Stop]) as sleep, \
                self.assertLogs("dexbot", "ERROR") as logs, self.assertRaises(Stop):
            dex_bot._watch_webhook(HOOK, KEY)
        self.assertEqual(ensure.call_count, 2)
        sleep.assert_called_with(3600)
        self.assertNotIn(KEY, "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
