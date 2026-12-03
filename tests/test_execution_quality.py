import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jupiter_exec
import live_gate
from execution_quality import record
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction


class ExecutionQualityTests(unittest.TestCase):
    def test_jsonl_event_is_append_only_and_machine_readable(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "execution.jsonl"
            self.assertTrue(record({"side": "buy", "execution_ms": 123.4}, path))
            self.assertTrue(record({"side": "sell", "execution_ms": 456.7}, path))
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([row["side"] for row in rows], ["buy", "sell"])
            self.assertEqual(rows[0]["execution_ms"], 123.4)

    # Test metadanych swapa: bramka L0 otwarta tylko tutaj, bez sieci.
    @patch.object(live_gate, "LIVE_ENTRIES_APPROVED", True)
    def test_jupiter_execute_result_compares_actual_output_to_quote(self):
        kp = Keypair()
        instruction = transfer(TransferParams(
            from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1,
        ))
        message = MessageV0.try_compile(kp.pubkey(), [instruction], [], Hash.default())
        tx = VersionedTransaction(message, [kp])
        order = {
            "transaction": base64.b64encode(bytes(tx)).decode(),
            "requestId": "request", "_router": "metis", "_in": 100,
            "_out": 200, "_fee_bps": 2, "_impact": 0.1,
        }
        execute_result = {
            "status": "Success", "code": 0, "signature": "signature",
            "totalInputAmount": "100", "totalOutputAmount": "190",
            "inputAmountResult": "100", "outputAmountResult": "190",
        }
        executor = jupiter_exec.Jupiter(kp)
        with patch.object(jupiter_exec, "JITO_ENABLED", False), \
             patch.object(executor, "order", return_value=order), \
             patch.object(executor, "_request", return_value=execute_result):
            result = executor.swap(jupiter_exec.SOL, "mint", 100)
        self.assertTrue(result["execution_actual"])
        self.assertEqual(result["quote_out_amount"], 200)
        self.assertEqual(result["out_amount"], 190)
        self.assertEqual(result["output_delta_pct"], -5.0)
        self.assertGreaterEqual(result["execution_ms"], 0)

    # Test metadanych swapa: bramka L0 otwarta tylko tutaj, bez sieci.
    @patch.object(live_gate, "LIVE_ENTRIES_APPROVED", True)
    def test_jito_result_is_marked_as_quote_estimate_not_actual_fill(self):
        kp = Keypair()
        instruction = transfer(TransferParams(
            from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1,
        ))
        message = MessageV0.try_compile(kp.pubkey(), [instruction], [], Hash.default())
        tx = VersionedTransaction(message, [kp])
        order = {
            "transaction": base64.b64encode(bytes(tx)).decode(),
            "requestId": "request", "_router": "metis", "_in": 100,
            "_out": 200, "_fee_bps": 2, "_impact": 0.1,
        }
        executor = jupiter_exec.Jupiter(kp)
        with patch.object(jupiter_exec, "JITO_ENABLED", True), \
             patch.object(executor, "order", return_value=order), \
             patch.object(executor, "latest_blockhash", return_value="blockhash"), \
             patch.object(executor, "_tip_tx_b64", return_value="tip"), \
             patch.object(executor, "_jito_submit", return_value="bundle"), \
             patch.object(executor, "_confirm_sig", return_value=True):
            result = executor.swap(jupiter_exec.SOL, "mint", 100)
        self.assertEqual(result["via"], "jito")
        self.assertFalse(result["execution_actual"])
        self.assertIsNone(result["output_delta_pct"])
        self.assertEqual(result["quote_out_amount"], 200)


if __name__ == "__main__":
    unittest.main()
