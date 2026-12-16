"""Strona Ustawień: skąd pochodzi wartość, przywracanie nadpisań, domyślne zgodne z botem."""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import settings_admin as sa
from gui import app as gui_app

ROOT = Path(__file__).resolve().parents[1]


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "settings.sqlite3"
        env = patch.dict(os.environ, {"SETTINGS_DB": str(self.db)})
        env.start()
        self.addCleanup(env.stop)
        for key in sa.SCHEMA:
            os.environ.pop(key, None)
        self.env_file = {}
        read = patch.object(gui_app.SETUP, "read_env", lambda _path: dict(self.env_file))
        read.start()
        self.addCleanup(read.stop)

    def test_source_is_panel_then_env_then_default(self):
        self.env_file = {"MIN_LIQ": "8000"}
        sa.update({"SCAN_SEC": "60"}, "owner")
        view = gui_app.admin_settings_view()
        self.assertEqual((view["SCAN_SEC"]["effective"], view["SCAN_SEC"]["source"]), ("60", "panel"))
        self.assertEqual((view["MIN_LIQ"]["effective"], view["MIN_LIQ"]["source"]), ("8000", "env"))
        self.assertEqual((view["MIN_AGE_MIN"]["effective"], view["MIN_AGE_MIN"]["source"]),
                         ("10", "default"))

    def test_view_works_before_any_setting_was_saved(self):
        self.assertFalse(self.db.exists())
        view = gui_app.admin_settings_view()
        self.assertEqual(view["AI_MODE"]["source"], "default")
        self.assertFalse(self.db.exists())          # samo oglądanie nie tworzy bazy

    def test_restore_removes_override_and_env_value_wins_again(self):
        self.env_file = {"MIN_LIQ": "8000"}
        sa.update({"MIN_LIQ": "2000", "NTFY_TOPIC": "alerts"}, "owner")
        self.assertEqual(gui_app.admin_settings_view()["MIN_LIQ"]["env_value"], "8000")
        self.assertEqual(gui_app.admin_settings_clear(["MIN_LIQ", "NTFY_TOPIC"]), ["MIN_LIQ"])
        view = gui_app.admin_settings_view()
        self.assertEqual((view["MIN_LIQ"]["effective"], view["MIN_LIQ"]["source"]), ("8000", "env"))
        self.assertEqual(sa.history()[0]["outcome"], "cleared")

    def test_restore_refuses_unknown_or_empty(self):
        for keys in ([], None, ["LIVE_MODE"], "MIN_LIQ"):
            with self.assertRaises(sa.SettingsError):
                gui_app.admin_settings_clear(keys)

    def test_defaults_shown_in_panel_match_the_bot(self):
        src = (ROOT / "dex_bot.py").read_text(encoding="utf-8") + \
            (ROOT / "ai_advisor.py").read_text(encoding="utf-8")
        for key, spec in sa.SCHEMA.items():
            if "default" not in spec or key.startswith("NTFY_"):
                continue
            m = re.search(r'os\.getenv\("%s",\s*"([^"]*)"\)' % key, src)
            self.assertIsNotNone(m, key)
            self.assertEqual(float(m.group(1)) if spec["type"] is float else m.group(1),
                             float(spec["default"]) if spec["type"] is float else spec["default"], key)


class SettingsPageMarkupTests(unittest.TestCase):
    """Formularz z panelu musi pokazywać wszystkie edytowalne klucze (poza listą wyciszeń)."""

    def test_every_schema_key_has_a_described_field(self):
        html = (ROOT / "gui" / "index.html").read_text(encoding="utf-8")
        block = html[html.index("const ST_FIELDS = {"):html.index("const ST_EVENTS")]
        for key in sa.SCHEMA:
            if key not in ("NTFY_MUTE", "PAPER_ADAPTIVE_MODE", "PAPER_DISABLED_ARMS"):   # mają własne przełączniki
                self.assertIn(f"  {key}: {{", block, key)


if __name__ == "__main__":
    unittest.main()
