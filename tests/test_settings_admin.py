"""Ustawienia: walidacja, atomowość, historia, brak sekretów."""
import tempfile
import threading
import unittest
from pathlib import Path

import settings_admin as sa


class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "settings.sqlite3"

    def test_valid_update_is_versioned_and_flags_restart(self):
        self.assertEqual(sa.update({"MIN_LIQ": "5000"}, "owner", self.path), ["MIN_LIQ"])
        sa.update({"MIN_LIQ": 6000}, "owner", self.path)
        row = sa.get_all(self.path)["MIN_LIQ"]
        self.assertEqual((row["value"], row["version"]), ("6000", 2))

    def test_config_reset_previews_needs_phrase_and_keeps_history(self):
        sa.update({"MIN_LIQ": "5000", "SCAN_SEC": "30"}, "owner", self.path)
        preview = sa.reset_config(path=self.path)
        self.assertEqual((preview["applied"], preview["would_clear"]), (False, ["MIN_LIQ", "SCAN_SEC"]))
        with self.assertRaises(ValueError):
            sa.reset_config(apply=True, confirm="yes", path=self.path)
        self.assertIn("value", sa.get_all(self.path)["MIN_LIQ"])          # nic nie skasowane
        self.assertTrue(sa.reset_config(True, sa.CONFIG_CONFIRM, path=self.path)["applied"])
        self.assertNotIn("value", sa.get_all(self.path)["MIN_LIQ"])
        self.assertEqual(sa.history(path=self.path)[0]["outcome"], "cleared")   # stara wartość do odzysku

    def test_bad_value_rejects_whole_batch_and_is_audited(self):
        with self.assertRaises(sa.SettingsError):
            sa.update({"MIN_LIQ": "100", "SCAN_SEC": "0"}, "owner", self.path)
        self.assertNotIn("value", sa.get_all(self.path)["MIN_LIQ"])
        self.assertTrue(sa.history(path=self.path)[0]["outcome"].startswith("rejected"))

    def test_unknown_and_secret_keys_are_refused(self):
        for key in ("WALLET_PRIVATE_KEY", "LIVE_MODE", "MAX_LIVE_LOSS_SOL"):
            with self.assertRaises(sa.SettingsError):
                sa.update({key: "x"}, "owner", self.path)

    def test_enum_and_nan(self):
        with self.assertRaises(sa.SettingsError):
            sa.update({"AI_MODE": "auto"}, "owner", self.path)
        with self.assertRaises(sa.SettingsError):
            sa.update({"MIN_LIQ": "nan"}, "owner", self.path)

    def test_history_records_actor_and_change(self):
        sa.update({"AI_MODE": "veto"}, "owner", self.path)
        sa.update({"AI_MODE": "off"}, "owner", self.path)
        newest = sa.history(path=self.path)[0]
        self.assertEqual((newest["actor"], newest["old"], newest["new"]), ("owner", "veto", "off"))

    def test_concurrent_updates_do_not_lose_versions(self):
        sa.update({"MIN_LIQ": "1"}, "owner", self.path)
        threads = [threading.Thread(target=sa.update,
                                    args=({"MIN_LIQ": str(i + 2)}, "owner", self.path))
                   for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sa.get_all(self.path)["MIN_LIQ"]["version"], 9)

    def test_export_has_only_stored_schema_keys(self):
        sa.update({"SCAN_SEC": "30"}, "owner", self.path)
        self.assertEqual(sa.export(self.path), {"SCAN_SEC": "30"})


if __name__ == "__main__":
    unittest.main()


class ApiTests(unittest.TestCase):
    def test_admin_routes_refuse_without_token(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from gui import app
        sent = []
        h = SimpleNamespace(_json=lambda obj, code=200: sent.append((code, obj)))
        with patch.object(app, "GUI_AUTH_TOKEN", ""):
            self.assertFalse(app.Handler._admin_ok(h))
        self.assertEqual(sent[0][0], 403)
        with patch.object(app, "GUI_AUTH_TOKEN", "t"):
            self.assertTrue(app.Handler._admin_ok(h))


class ResolverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "s.sqlite3"

    def test_store_wins_over_environment(self):
        from unittest.mock import patch
        sa.update({"MIN_LIQ": "9000"}, "owner", self.path)
        with patch.dict("os.environ", {"MIN_LIQ": "15000", "SCAN_SEC": "99"}):
            sa.apply_to_environ(self.path)
            import os
            self.assertEqual((os.environ["MIN_LIQ"], os.environ["SCAN_SEC"]), ("9000", "99"))

    def test_broken_store_keeps_environment(self):
        from unittest.mock import patch
        self.path.write_bytes(b"not a database")
        with patch.dict("os.environ", {"MIN_LIQ": "15000"}):
            self.assertEqual(sa.apply_to_environ(self.path), {})
            import os
            self.assertEqual(os.environ["MIN_LIQ"], "15000")

    def test_clear_removes_override_and_is_audited(self):
        sa.update({"MIN_LIQ": "9000"}, "owner", self.path)
        sa.clear("MIN_LIQ", "setup", self.path)
        self.assertEqual(sa.export(self.path), {})
        self.assertEqual(sa.history(path=self.path)[0]["outcome"], "cleared")
