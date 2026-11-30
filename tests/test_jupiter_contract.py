"""Kontrakt wywołań między dex_bot.py / live_check.py a jupiter_exec.Jupiter.

Testy statyczne (AST + ``inspect.signature``) i testy ``swap`` na atrapach.
Żadnej sieci i żadnych środków.

Znane naruszenia (błąd B0, naprawa w etapie L2) są wyliczone jawnie i mają testy
``expectedFailure``. Po naprawie zestaw zgłosi "unexpected success" - wtedy
należy usunąć wpis z KNOWN_VIOLATIONS i dekorator.
"""

import ast
import base64
import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import dex_bot
import jupiter_exec
import live_gate

ROOT = Path(__file__).resolve().parents[1]
CALLERS = ("dex_bot.py", "live_check.py")
RECEIVERS = {"ex", "executor", "self.executor"}
# dex_bot nazywa ``ex`` także pulę wątków w LiveSource.
THREAD_POOL_METHODS = {"map", "submit", "shutdown"}
KNOWN_VIOLATIONS = {
    ("dex_bot.py", "sell_all"): "nie wiąże się z sygnaturą",
    ("live_check.py", "sell_all"): "argument pozycyjny trafia w slippage_bps",
}


def executor_calls(filename):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and ast.unparse(node.func.value) in RECEIVERS
                and node.func.attr not in THREAD_POOL_METHODS):
            yield node


def violation(call):
    """None, gdy wywołanie pasuje do prawdziwej sygnatury."""
    method = getattr(jupiter_exec.Jupiter, call.func.attr, None)
    if method is None:
        return "brak takiej metody"
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return "rozpakowanie argumentów - nie da się zweryfikować"
    signature = inspect.signature(method)
    try:
        bound = signature.bind(object(), *range(len(call.args)),
                               **{k.arg: None for k in call.keywords})
    except TypeError:
        return "nie wiąże się z sygnaturą"
    if "slippage_bps" in bound.arguments:
        position = list(signature.parameters).index("slippage_bps")
        if len(call.args) >= position:  # self nie jest w call.args
            return "argument pozycyjny trafia w slippage_bps"
    return None


class CallSignatureTests(unittest.TestCase):
    def test_callers_use_the_expected_methods(self):
        used = {call.func.attr for name in CALLERS for call in executor_calls(name)}
        self.assertTrue({"buy_sol", "sell_all", "token_balance", "sol_balance",
                         "quote", "check_entry"} <= used, used)

    def test_no_violations_beyond_the_documented_ones(self):
        found = {}
        for name in CALLERS:
            for call in executor_calls(name):
                problem = violation(call)
                if problem:
                    found[(name, call.func.attr)] = problem
        self.assertEqual(found, KNOWN_VIOLATIONS)

    @unittest.expectedFailure
    def test_b0_dex_bot_sell_matches_signature(self):
        self.assertEqual([violation(c) for c in executor_calls("dex_bot.py")
                          if c.func.attr == "sell_all"], [None])

    @unittest.expectedFailure
    def test_b0_live_check_sell_does_not_pass_amount_as_slippage(self):
        self.assertEqual([violation(c) for c in executor_calls("live_check.py")
                          if c.func.attr == "sell_all"], [None])

    @unittest.expectedFailure
    def test_b0_engine_sell_reaches_swap_on_the_real_class(self):
        executor = jupiter_exec.Jupiter(None)
        result = {"out_amount": 10**7, "sig": "s", "in_amount": 100}
        with patch.object(executor, "token_balance", return_value=100), \
             patch.object(executor, "sol_balance", return_value=10**9), \
             patch.object(executor, "swap", return_value=result) as swap, \
             patch.object(dex_bot, "record_execution", None), \
             patch.object(dex_bot.Engine, "_write_live"):
            engine = dex_bot.Engine(persist=False, executor=executor)
            engine._live_sell({"mint": "m", "name": "t", "arm": "momentum_fast",
                               "real_qty": 100, "sol_in": 0.01}, "stop")
        swap.assert_called_once()

    def test_every_signature_used_by_callers_is_pinned(self):
        """Zmiana sygnatury w jupiter_exec musi być świadoma."""
        expected = {
            "buy_sol": "(self, mint, sol_amount, slippage_bps=None)",
            "sell_all": "(self, mint, slippage_bps=None)",
            "swap": "(self, inp, out, amount, slippage_bps=None)",
            "quote": "(self, inp, out, amount, slippage_bps=None)",
            "token_balance": "(self, mint)",
            "sol_balance": "(self)",
        }
        for name, text in expected.items():
            with self.subTest(name=name):
                self.assertEqual(str(inspect.signature(getattr(jupiter_exec.Jupiter, name))), text)


class SwapContractTests(unittest.TestCase):
    """Kształt odpowiedzi, którego oczekuje dex_bot, i brak ponawiania /execute."""

    def setUp(self):
        self.executor = jupiter_exec.Jupiter(None)
        self.executor.kp = MagicMock()
        order = {"transaction": base64.b64encode(b"tx").decode(), "requestId": "r1",
                 "_router": "iris", "_in": "100", "_out": "200", "_fee_bps": 5, "_impact": 0.1}
        signed = SimpleNamespace(signatures=["sig-1"])
        patches = [
            patch.object(self.executor, "order", return_value=order),
            patch.object(jupiter_exec.VersionedTransaction, "from_bytes", return_value=object()),
            patch.object(self.executor, "_sign", return_value=_Signed(signed)),
            patch.object(jupiter_exec, "JITO_ENABLED", False),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_sell_returns_fields_used_by_engine_and_executes_once(self):
        response = {"status": "Success", "code": 0, "signature": "sig-1",
                    "totalInputAmount": "100", "totalOutputAmount": "190"}
        with patch.object(self.executor, "_request", return_value=response) as request:
            result = self.executor.swap("mint", jupiter_exec.SOL, 100)
        self.assertTrue({"sig", "in_amount", "out_amount", "router", "fee_bps", "via"} <= set(result))
        self.assertEqual((result["in_amount"], result["out_amount"]), (100, 190))
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["retries"], 1)

    def test_failed_execute_raises_and_is_not_repeated(self):
        with patch.object(self.executor, "_request",
                          return_value={"status": "Failed", "code": -1}) as request:
            with self.assertRaises(jupiter_exec.JupiterError):
                self.executor.swap("mint", jupiter_exec.SOL, 100)
        request.assert_called_once()

    def test_buy_sol_passes_lamports_when_gate_is_open_in_test(self):
        with patch.object(live_gate, "LIVE_ENTRIES_APPROVED", True), \
             patch.object(self.executor, "swap", return_value={"sig": "x"}) as swap:
            self.executor.buy_sol("mint", 0.05)
        swap.assert_called_once_with(jupiter_exec.SOL, "mint", 50_000_000, slippage_bps=None)


class OutcomeClassificationTests(unittest.TestCase):
    """Silnik może ponawiać tylko po "not_sent" i "onchain_failed"."""

    setUp = SwapContractTests.setUp

    def outcome(self, **patches):
        started = [patch.object(self.executor, name, **kw) for name, kw in patches.items()]
        for patcher in started:
            patcher.start()
        try:
            with self.assertRaises(jupiter_exec.JupiterError) as caught:
                self.executor.swap("mint", jupiter_exec.SOL, 100)
        finally:
            for patcher in started:
                patcher.stop()
        return caught.exception.outcome

    def test_errors_before_sending_are_not_sent(self):
        boom = {"side_effect": RuntimeError("x")}
        for name, kw in (("order", boom), ("order", {"return_value": {"_router": "r"}}),
                         ("_sign", boom),
                         ("order", {"side_effect": jupiter_exec.JupiterError("429")})):
            with self.subTest(name=name, kw=kw):
                self.assertEqual(self.outcome(**{name: kw}), "not_sent")

    def test_missing_sell_balance_is_not_sent(self):
        with patch.object(self.executor, "token_balance", return_value=0):
            with self.assertRaises(jupiter_exec.JupiterNotSent):
                self.executor.sell_all("mint")

    def test_errors_during_or_after_execute_are_unknown(self):
        for kw in ({"side_effect": jupiter_exec.JupiterError("timeout")},
                   {"return_value": {"status": "Failed", "code": -1, "signature": "s"}}):
            with self.subTest(kw=kw):
                self.assertEqual(self.outcome(_request=kw), "unknown")

    def test_chain_failure_needs_confirmed_commitment(self):
        def status(level):
            return {"value": [{"err": {"x": 1}, "confirmationStatus": level}]}

        with patch.object(self.executor, "_rpc", return_value=status("confirmed")):
            with self.assertRaises(jupiter_exec.JupiterTxFailed):
                self.executor._confirm_sig("s", timeout=5)
        with patch.object(self.executor, "_rpc", return_value=status("processed")), \
             patch.object(jupiter_exec.time, "sleep"), \
             patch.object(jupiter_exec.time, "time", side_effect=[0, 0, 10]):
            self.assertFalse(self.executor._confirm_sig("s", timeout=5))


class _Signed:
    """Minimalna podpisana transakcja: ``bytes()`` i lista podpisów."""

    def __init__(self, inner):
        self.signatures = inner.signatures

    def __bytes__(self):
        return b"signed"


if __name__ == "__main__":
    unittest.main()
