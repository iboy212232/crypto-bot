import hashlib
import json
import os
import tempfile
import unittest
import zipfile

from tests.test_android_api import call


def pack(path, files):
    manifest = {"format": "cryptobot-export", "version": 1,
                "files": {n: {"rows": 1, "sha256": hashlib.sha256(t.encode()).hexdigest()} for n, t in files.items()}}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for name, text in files.items():
            z.writestr(name, text)


def model(mult, cell="a|liq:<10k|age:<30m|m5:0-10"):
    return json.dumps({"kind": "learner-mults", "version": 1, "cells": ["arm", "liq_b", "age_b", "m5_b"],
                       "n_train": 500, "gate": {"delta_usd": 1.0}, "mults": {cell: mult}})


class DataTransferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "phone")
        os.mkdir(self.dir)
        open(os.path.join(self.dir, ".env"), "w").close()
        self.zip = os.path.join(tmp.name, "x.zip")

    def run_import(self, categories):
        return call(self.dir, f"android_api.import_apply(d, {self.zip!r}, {json.dumps(json.dumps(categories))})")

    def test_bad_files_are_rejected_whole(self):
        cases = [{"ml/learner.json": model(5)}, {"ml/learner.json": model(1, "../x")},
                 {"../evil": "x"}, {"model.joblib": "x"},
                 {"memory.jsonl": json.dumps({"event_id": "e", "ts": "nan", "arm": "a", "pnl_pct": 1,
                                              "bucket_key": "a|liq:<10k|age:<30m|m5:0-10"})},
                 {"memory.jsonl": json.dumps({"event_id": "e", "ts": 1, "arm": "b", "pnl_pct": 1,
                                              "bucket_key": "a|liq:<10k|age:<30m|m5:0-10"})}]
        for files in cases:
            pack(self.zip, files)
            self.assertIn("error", call(self.dir, f"android_api.import_preview(d, {self.zip!r})"), files)
        pack(self.zip, {"ml/learner.json": model(1)})
        with zipfile.ZipFile(self.zip, "a") as z:
            z.writestr("pnl.csv", "poza manifestem")
        self.assertIn("error", call(self.dir, f"android_api.import_preview(d, {self.zip!r})"))

    def test_import_adds_once_and_never_changes_balance(self):
        trade = ("trade_id,ts,arm,name,mint,pool,entry_ts,entry_price,exit_price,qty,usd,pnl_usd,pnl_pct,reason,hold_min\n"
                 "t-1,2000,a,AAA,Mint1,p,1000,1,2,10,10,10,100,tp,5\n")
        memory = json.dumps({"event_id": "e1", "ts": 2000, "arm": "a", "bucket_key": "a|liq:<10k|age:<30m|m5:0-10",
                             "pnl_pct": 100, "mint": "Mint1", "'; DROP TABLE x": 1}) + "\n"
        pack(self.zip, {"trades.csv": trade, "memory.jsonl": memory, "ml/learner.json": model(0.5)})
        before = call(self.dir, "android_api.state(d)")["equity_usd"]
        shown = call(self.dir, f"android_api.import_preview(d, {self.zip!r})")["categories"]
        self.assertEqual({k: v["new"] for k, v in shown.items()}, {"trades": 1, "memory": 1, "model": 1})
        self.assertEqual(self.run_import(["trades", "memory", "model"])["added"], {"trades": 1, "memory": 1, "model": 1})
        self.assertEqual(self.run_import(["trades", "memory", "model"])["added"], {"trades": 0, "memory": 0, "model": 0})
        state = call(self.dir, "android_api.state(d)")
        self.assertEqual((state["equity_usd"], len(state["trades"])), (before, 1))
        got = call(self.dir, "android_api.model(d)")
        self.assertEqual((got["mode"], got["proposal"]["cells"]), ("shadow", 1))

        self.assertTrue(call(self.dir, "android_api.model_mode(d, 'active')")["ok"])
        self.assertEqual(call(self.dir, "android_api.model(d)")["mode"], "active")
        self.assertFalse(call(self.dir, "android_api.model_mode(d, 'live')")["ok"])

        out = os.path.join(self.dir, "out.zip")
        self.assertTrue(call(self.dir, f"""android_api.export_data(d, {out!r}, '["trades","pnl","memory","intel","strategy","model"]')""")["ok"])
        again = call(self.dir, f"android_api.import_preview(d, {out!r})")["categories"]
        self.assertEqual({k: v["new"] for k, v in again.items() if v["new"]}, {})
        with zipfile.ZipFile(out) as z:
            self.assertFalse([n for n in z.namelist() if "env" in n])

    def test_training_without_data_explains(self):
        self.assertIn("Za mało danych", call(self.dir, "android_api.model_train(d)")["message"])


if __name__ == "__main__":
    unittest.main()
