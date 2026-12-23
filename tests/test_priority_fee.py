import unittest
from unittest.mock import patch

import jupiter_exec


class PriorityFeeTests(unittest.TestCase):
    def params(self, fee, taker):
        answer = {"inAmount": "10", "outAmount": "20"}
        with patch.object(jupiter_exec, "PRIORITY_FEE_LAMPORTS", fee), \
             patch.object(jupiter_exec.Jupiter, "_request", return_value=answer) as request:
            jupiter_exec.Jupiter(None).order("a", "b", 10, taker=taker)
        return request.call_args.kwargs["params"]

    def test_custom_fee_is_a_cap_on_real_orders_only(self):
        sent = self.params(200_000, "wallet")
        self.assertEqual((sent["priorityFeeLamports"], sent["broadcastFeeType"]), ("200000", "maxCap"))
        for fee, taker in ((200_000, None), (None, "wallet")):
            sent = self.params(fee, taker)
            self.assertNotIn("priorityFeeLamports", sent)
            self.assertNotIn("broadcastFeeType", sent)

    def test_setting_is_validated(self):
        for raw in (None, "", "  "):
            self.assertIsNone(jupiter_exec._priority_fee(raw))
        self.assertEqual(jupiter_exec._priority_fee(" 4000000 "), 4_000_000)
        for raw in ("0", "-5", "0.001", "abc", "²", "4000001"):
            with self.assertLogs("jupiter", "ERROR"):
                self.assertIsNone(jupiter_exec._priority_fee(raw))


if __name__ == "__main__":
    unittest.main()
